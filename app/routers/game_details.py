"""The game card's data: one JSON answer per game, from our cache or, when it is missing or old, from Steam (two sources) and ProtonDB.

`GET /games/{appid}/details` is for the signed-in person's own games only (the library, hidden or not, or the wishlist): another appid is a 404, like the wishlist's.
That is not secrecy (the data is public and shared) but a limit on what an account can make our server fetch.
Steam is asked at most once per game per `DETAILS_MAX_AGE_DAYS` by anyone;
if Steam is down and an older copy exists, the old copy is served (a card with week-old tags beats no card), otherwise 503 `steam_unavailable`.
ProtonDB (steam/client.get_protondb_tier) and the store website's own answer (get_store_page: Metacritic, DLC, PEGI)
are best-effort extras and never make the request fail.
No link is stored or sent for the game itself: the page builds those from the appid (static/js/game-card.js).
Images are sent as full addresses on Valve's hosts, which the Content-Security-Policy allows (app/security.py).
The cover comes with a fallback (the wide store header): a few games have no tall library image and Steam answers 404 for it.
The answer may be kept by the person's own browser for `BROWSER_CACHE_SECONDS` (`private`: a shared cache must not hand it to somebody else, since access is per account).
"""

import asyncio
import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from app.db import crud
from app.db.models import GameDetails
from app.db.session import get_db, run_db
from app.doesthedogdie.service import flags_for_details
from app.ratelimit import DETAILS_LIMIT, limiter
from app.routers.common import CurrentSteamId
from app.steam.client import (
    SteamRequestError,
    SteamUnavailableError,
    get_protondb_tier,
    get_store_details,
    get_store_items,
    get_store_page,
    get_tag_names,
)

#: A stored card is trusted this long.
# Descriptions and tags change rarely, a week keeps the Steam traffic small.
DETAILS_MAX_AGE_DAYS = 7
#: The stored tag names are asked for again, when an id is missing, no more often than this (one request returns all of them, so asking per game would be waste).
TAG_NAMES_RETRY_HOURS = 24

#: Valve's image hosts.
# Covers sit on the first (the file names are Steam's own, recorded by the probe), screenshot paths on the second.
COVER_URL = "https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/library_600x900.jpg"
#: The wide store header, for the games without a library image (not every game has one, so the page falls back to it when the first fails).
# Both addresses are also written in static/js/game-card.js so the cover can start loading before this answer arrives; a test keeps the two in step.
HEADER_URL = "https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg"
SCREENSHOT_BASE = "https://shared.akamai.steamstatic.com/store_item_assets/"

#: How long the person's browser may reuse an answer without asking again.
# An hour is short against the server's own week (DETAILS_MAX_AGE_DAYS) and long enough that reopening cards in one sitting costs no request.
BROWSER_CACHE_SECONDS = 3600

#: Steam's Deck rating numbers as words for the page.
DECK_WORDS = {3: "verified", 2: "playable", 1: "unsupported", 0: "unknown"}

router = APIRouter()
_tags_asked_at: datetime.datetime | None = None  # per process; an outage of the tag list must not turn every card into a retry


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def _lacks_dlc_names(row: GameDetails) -> bool:
    """True for a row saved before the card listed add-ons: it counts them (or knows the base game's name) but has neither their names nor the base game's id,
    or whose lines were saved before they carried a cover path, or that has a Metacritic score but never saved the link to its page.
    Such a row is refreshed at its next opening instead of waiting out the week, so the pop-up works for games already seen.
    A row whose lookup of names failed is the same case on purpose: the next opening tries again."""
    page = (row.info or {}).get("page") or {}
    unnamed = page.get("dlc_count", 0) > 0 and "dlc" not in page
    no_image_key = any("image" not in entry for entry in page.get("dlc") or [])  # saved when the lines had no cover path yet
    no_critic_link = page.get("metacritic") is not None and "metacritic_url" not in page  # saved before the card linked to Metacritic
    return unnamed or no_image_key or no_critic_link or (bool(page.get("dlc_of")) and "dlc_of_appid" not in page)


def _is_fresh(row: GameDetails | None) -> bool:
    return row is not None and _now() - row.fetched_at < datetime.timedelta(days=DETAILS_MAX_AGE_DAYS) and not _lacks_dlc_names(row)


async def _with_dlc_names(page: dict[str, Any] | None) -> dict[str, Any] | None:
    """The store page's facts with `dlc_ids` swapped for `dlc`: [{"appid", "name", "image"}], in Steam's order, only the add-ons Steam names.
    `image` is the header's path under SCREENSHOT_BASE, or None when Steam gave none (the page then tries the fixed address).

    One GetItems call (the names are not in `appdetails`).
    If Steam cannot answer, `dlc` is left out, which `_lacks_dlc_names` reads as "ask again next time";
    an add-on the store does not show is left out of the list but still counted in `dlc_count`."""
    if page is None:
        return None
    ids = page.pop("dlc_ids", [])
    if ids:
        try:
            items = {item.appid: item for item in await get_store_items(ids, with_assets=True)}
        except (SteamUnavailableError, SteamRequestError):
            return page
        page["dlc"] = [{"appid": appid, "name": items[appid].name, "image": items[appid].header_path} for appid in ids if appid in items and items[appid].name]
    else:
        page["dlc"] = []
    return page


async def _tag_names(db: Session, tag_ids: list[int]) -> dict[int, str]:
    """Names for the tag ids, asking Steam for the whole list only if one is missing (and not too often)."""
    global _tags_asked_at
    names = await run_db(crud.get_tag_names, db, tag_ids)
    if len(names) < len(tag_ids) and (_tags_asked_at is None or _now() - _tags_asked_at > datetime.timedelta(hours=TAG_NAMES_RETRY_HOURS)):
        _tags_asked_at = _now()
        try:
            await run_db(crud.replace_tag_names, db, await get_tag_names())
        except (SteamUnavailableError, SteamRequestError):
            _tags_asked_at = None  # try again at the next card
        names = await run_db(crud.get_tag_names, db, tag_ids)
    return names


def _info(row: GameDetails) -> dict[str, Any]:
    """The stored `info` flattened for the page, with "nothing known" for whatever a row does not have."""
    info = row.info or {}
    page = info.get("page") or {}
    return {
        "developers": info.get("developers") or [],
        "publishers": info.get("publishers") or [],
        "reviews": info.get("reviews"),
        "players": info.get("players"),
        "metacritic": page.get("metacritic"),
        "metacritic_url": page.get("metacritic_url"),
        "dlc_count": page.get("dlc_count") or 0,
        # Each line's cover as a full address (None: the page tries the fixed one, see static/js/game-card.js).
        "dlc": [{"appid": entry["appid"], "name": entry["name"], "image": SCREENSHOT_BASE + entry["image"] if entry.get("image") else None} for entry in page.get("dlc") or []],
        "dlc_of": page.get("dlc_of"),
        "dlc_of_appid": page.get("dlc_of_appid"),
        "pegi": page.get("pegi"),
    }


@router.get("/games/{appid}/details")
@limiter.limit(DETAILS_LIMIT)
async def game_details(request: Request, response: Response, appid: int, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """The card's data for one of the person's own games.
    401 not signed in, 404 `not_found`, 503 `steam_unavailable` (nothing stored to fall back on)."""
    if steamid is None:
        raise HTTPException(status_code=401, detail="Not logged in")
    if not (await run_db(crud.owns_game, db, steamid, appid) or await run_db(crud.is_on_wishlist, db, steamid, appid)):
        raise HTTPException(status_code=404, detail="not_found")
    row = await run_db(crud.get_game_details, db, appid)
    if not _is_fresh(row):
        try:
            fetched = await get_store_details(appid)
        except (SteamUnavailableError, SteamRequestError):
            if row is None:
                raise HTTPException(status_code=503, detail="steam_unavailable") from None
        else:
            if fetched is None:
                if row is None:
                    raise HTTPException(status_code=404, detail="no_details")  # the store does not know this app: nothing to show
            else:
                tier, store_page = await asyncio.gather(get_protondb_tier(appid), get_store_page(appid))  # independent, so neither waits for the other
                store_page = await _with_dlc_names(store_page)
                row = await run_db(crud.save_game_details, db, fetched, tier, store_page)
    assert row is not None
    response.headers["Cache-Control"] = f"private, max-age={BROWSER_CACHE_SECONDS}"
    names = await _tag_names(db, list(row.tag_ids))
    return {
        "appid": appid,
        "name": await run_db(crud.get_game_name, db, appid),
        "description": row.short_description,
        "release_year": row.release_date.year if row.release_date else None,
        "platforms": {"windows": row.windows, "mac": row.mac, "linux": row.linux},
        "deck": DECK_WORDS.get(row.deck_category) if row.deck_category is not None else None,
        "protondb": row.protondb_tier,
        "cover": COVER_URL.format(appid=appid),
        "cover_fallback": HEADER_URL.format(appid=appid),
        # Where Steam says the images are, for the games whose images are not at the fixed addresses above (the page tries these after them).
        "cover_more": [SCREENSHOT_BASE + path for path in row.cover_paths],
        "screenshots": [SCREENSHOT_BASE + path for path in row.screenshots],
        # Whether the spider and snake check exists and, if somebody pressed it in the last 30 days, its three badges (null: the card shows the button).
        # Never asks DoesTheDogDie.
        "content_flags": await flags_for_details(db, appid),
        "info": _info(row),
        "tags": [names[tagid] for tagid in row.tag_ids if tagid in names],
        "fetched_at": row.fetched_at.isoformat(),
    }