"""Wishlist endpoints: fetch the person's Steam wishlist, list it, tick games for "Next I'm buying", pick one, and the "Bought" button.

All JSON, for the wishlist panel's script (like routers/folders.py), and all about the signed-in person only.
A refused request is an HTTP error whose `detail` is a short code; the page turns it into words (the texts live in the templates).

What this is not: there is no hide and no Steam-side removal.
The wishlist is a copy of what Steam lists (models.WishlistGame), refreshed only by pressing "Fetch wishlist", and Steam's own wishlist cannot be changed from here.
Hiding a library game does not touch it (docs/ARCHITECTURE.md, section 8).

Steam is called from two places: "Fetch wishlist" (the list, then the game details in batches) and "Bought" (the library again).
The per-process slot count and the per-person cooldowns are what keep one person or script from making us hammer Steam;
a per-address limit (app/ratelimit.py) sits in front.
"""

import asyncio
import datetime
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.config import settings
from app.db import crud
from app.db.session import get_db, run_db
from app.randomizer import pick_random_game
from app.ratelimit import WISHLIST_FETCH_LIMIT, WISHLIST_LIMIT, limiter
from app.routers.common import CurrentSteamId, format_usd
from app.steam.client import SteamUnavailableError, WishlistAccessError, get_owned_games, get_store_items, get_wishlist

logger = logging.getLogger(__name__)

router = APIRouter()

# At most this many wishlist or "Bought" calls to Steam run at once in THIS worker process
# (the same size as the library's, but a pool of its own: routers do not import each other, and a wishlist fetch should not be refused because libraries are syncing).
# Per process, like Settings.max_concurrent_syncs.
_slots = asyncio.Semaphore(settings.max_concurrent_syncs)


class WishlistTicks(BaseModel):
    """The panel's tick changes: appids to tick and to untick (`untick` wins if an appid is in both, like `exclude` in /games/inclusion)."""

    tick: list[int] = []
    untick: list[int] = []


class BoughtGame(BaseModel):
    """The "Bought" button's request: the wishlist game the person says they bought."""

    appid: int


def _require_login(steamid: str | None) -> str:
    if steamid is None:
        raise HTTPException(status_code=401, detail="Not logged in")
    return steamid


def _iso(value: datetime.datetime | None) -> str | None:
    """Naive UTC (see models.utcnow) as ISO 8601 with a Z, the same form as the data export."""
    return value.replace(microsecond=0).isoformat() + "Z" if value else None


def _cooldown(retry_after: int) -> JSONResponse:
    """429 for a person who has to wait: the code, the seconds (also as the standard header), and nothing else."""
    return JSONResponse({"detail": "cooldown", "retry_after": retry_after}, status_code=429, headers={"Retry-After": str(retry_after)})


@router.get("/wishlist")
@limiter.limit(WISHLIST_LIMIT)
async def list_wishlist(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """The person's wishlist, alphabetical, with when it was fetched (`fetched_at` is null until the first fetch: the panel's "never fetched" state)."""
    owner = _require_login(steamid)
    games = await run_db(crud.get_wishlist_games, db, owner)
    fetched_at = await run_db(crud.get_wishlist_fetched_at, db, owner)
    return {
        "fetched_at": _iso(fetched_at),
        "max": settings.max_wishlist_per_user,
        "games": [
            {
                "appid": game.appid,
                "name": game.name,
                "priority": game.priority,
                "date_added": _iso(game.date_added),
                "ticked": game.included_in_pick,
                "price_usd_cents": game.price_usd_cents,
                # The text the page shows ("$9.99"), formatted once on the server (common.format_usd) so no script formats money.
                "price": format_usd(game.price_usd_cents),
            }
            for game in games
        ],
    }


@router.post("/wishlist/fetch")
@limiter.limit(WISHLIST_FETCH_LIMIT)
async def fetch_wishlist(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """Fetch the wishlist from Steam and make the stored copy match it.

    Guarded like the library fetch: a per-process cap on simultaneous fetches (503 `busy`, not queued), a per-person cooldown (429 `cooldown`),
    and Steam failures that do not burn the cooldown (503 `steam_unavailable`; 502 `wishlist_unreadable` when Steam answers but will not show the list).
    Nothing is stored unless BOTH Steam answers (the list, then the game details) arrived, so a failure leaves the old wishlist as it was.
    """
    owner = _require_login(steamid)
    # Refuse instead of queueing; no await sits between locked() and the `async with`, so nobody can take the last slot in between (same as routers/library.py).
    if _slots.locked():
        raise HTTPException(status_code=503, detail="busy")

    async with _slots:
        claim = await run_db(crud.claim_wishlist_fetch, db, owner, settings.wishlist_cooldown_seconds)
        if not claim.granted:
            return _cooldown(claim.retry_after)
        try:
            entries = await get_wishlist(owner, settings.steam_api_key)
            # Only the games that will be stored are asked about: a very long wishlist must not cost a call per fifty games it cannot keep.
            wanted, _truncated = crud.limit_wishlist(entries, settings.max_wishlist_per_user)
            items = await get_store_items([entry.appid for entry in wanted])
            result = await run_db(crud.sync_wishlist, db, owner, entries, items, cap=settings.max_wishlist_per_user)
        except SteamUnavailableError:
            await run_db(crud.release_wishlist_claim, db, owner, claim)
            raise HTTPException(status_code=503, detail="steam_unavailable") from None
        except WishlistAccessError as error:
            await run_db(crud.release_wishlist_claim, db, owner, claim)
            # WARNING, not ERROR: with a good key this is usually the person's privacy setting, which is not our bug; with a bad one it is, and the number tells which.
            logger.warning("Steam would not show a wishlist (eresult %s)", error.eresult)
            raise HTTPException(status_code=502, detail="wishlist_unreadable") from None
        except Exception:
            # Our bug or a bad API key, not the person's doing: do not make them wait out the cooldown for it either.
            await run_db(crud.release_wishlist_claim, db, owner, claim)
            raise

    return {"count": result.count, "added": result.added, "removed": result.removed, "truncated": result.truncated, "fetched_at": _iso(claim.stamp)}


@router.post("/wishlist/ticks")
@limiter.limit(WISHLIST_LIMIT)
async def update_wishlist_ticks(request: Request, changes: WishlistTicks, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """Tick and untick wishlist games, for "Next I'm buying".
    Returns how many are ticked now, from the source of truth, like /games/inclusion."""
    owner = _require_login(steamid)
    untick = set(changes.untick)
    updated = await run_db(crud.set_wishlist_ticks, db, owner, [appid for appid in changes.tick if appid not in untick], True)
    updated += await run_db(crud.set_wishlist_ticks, db, owner, changes.untick, False)
    pool = await run_db(crud.get_wishlist_pick_pool, db, owner)
    return {"updated": updated, "pick_pool": len(pool)}


@router.post("/wishlist/pick")
@limiter.limit(WISHLIST_LIMIT)
async def pick_next_purchase(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """"Next I'm buying": one ticked wishlist game at random.
    404 `wishlist_empty` if there is no wishlist yet, 404 `none_ticked` if every game is unticked."""
    owner = _require_login(steamid)
    pool = await run_db(crud.get_wishlist_pick_pool, db, owner)
    if not pool:
        has_games = bool(await run_db(crud.get_wishlist_games, db, owner))
        raise HTTPException(status_code=404, detail="none_ticked" if has_games else "wishlist_empty")
    chosen = pick_random_game(pool)
    return {"appid": chosen.appid, "name": chosen.name, "price_usd_cents": chosen.price_usd_cents, "price": format_usd(chosen.price_usd_cents)}


@router.post("/wishlist/bought")
@limiter.limit(WISHLIST_FETCH_LIMIT)
async def mark_bought(request: Request, body: BoughtGame, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """The "Bought" button: check that the game is really in the library now, and only then take it off the wishlist.

    If the library already holds the game (a fetch since the purchase, or it is hidden: still owned), no call to Steam is made.
    Otherwise the library is fetched again through the same per-person cooldown as "Fetch my games" (429 `cooldown`),
    and merged like that button does (new games added, games Steam no longer lists hidden, with the same guards), because the point is a library that is up to date.
    `bought` is false when the game is still missing: Steam can take a moment to show a purchase, and the page tells the person to double-check on Steam.
    A game that is not on the person's wishlist is a 404, whoever it belongs to.
    """
    owner = _require_login(steamid)
    if not await run_db(crud.is_on_wishlist, db, owner, body.appid):
        raise HTTPException(status_code=404, detail="not_found")

    hidden, skipped = 0, None
    if not await run_db(crud.owns_game, db, owner, body.appid):
        if _slots.locked():
            raise HTTPException(status_code=503, detail="busy")
        async with _slots:
            claim = await run_db(crud.claim_sync, db, owner, settings.sync_cooldown_seconds)
            if not claim.granted:
                return _cooldown(claim.retry_after)
            try:
                owned_games = await get_owned_games(owner, settings.steam_api_key)
                result = await run_db(
                    crud.sync_library,
                    db,
                    owner,
                    owned_games,
                    max_share=settings.sync_hide_max_share,
                    free_allowance=settings.sync_hide_free_allowance,
                )
            except SteamUnavailableError:
                await run_db(crud.release_sync_claim, db, owner, claim)
                raise HTTPException(status_code=503, detail="steam_unavailable") from None
            except Exception:
                await run_db(crud.release_sync_claim, db, owner, claim)
                raise
        hidden, skipped = result.hidden, result.skipped
        if not await run_db(crud.owns_game, db, owner, body.appid):
            return {"bought": False, "hidden": hidden, "skipped": skipped}

    await run_db(crud.remove_from_wishlist, db, owner, body.appid)
    return {"bought": True, "hidden": hidden, "skipped": skipped}