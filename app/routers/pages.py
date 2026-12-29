"""The pages a person looks at: `/` (the landing page for a visitor, the index with its library, folders, main and wishlist panels for a signed-in person),
and the library's random pick (JSON, shown in a dialog).

Slice 4 made the index a panel layout: the library list beside the main panel, with search and select/deselect all,
and the user's Steam display name instead of the raw SteamID.
"""

import datetime
import logging
from pathlib import Path

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.config import settings
from app.achievements import service as achievements
from app.db import crud
from app.db.session import get_db, run_db
from app.randomizer import pick_random_game
from app.ratelimit import RANDOMIZE_LIMIT, limiter
from app.routers.common import CurrentSteamId, price_parts, templates
from app.steam.pricing import is_stale

router = APIRouter()
logger = logging.getLogger(__name__)

# The landing page's screenshots are real captures the owner makes, so they are plain files that can be added or replaced without touching code.
# Each name is one feature row of templates/landing.html, served as /static/landing/<name>.png.
LANDING_IMAGE_DIR = Path(__file__).resolve().parent.parent / "static" / "landing"
LANDING_SHOTS = ("pick", "pool", "wishlist")


def landing_screenshots() -> dict[str, str | None]:
    """URL of each landing screenshot, or None while its file does not exist, so the page never shows a broken image.
    Checked on every request (three `stat` calls), so a file dropped in shows up without a restart."""
    return {name: f"/static/landing/{name}.png" if (LANDING_IMAGE_DIR / f"{name}.png").is_file() else None for name in LANDING_SHOTS}


# Messages shown as a dialog on the index or the landing page (templates/index.html, landing.html),
# selected by the `?notice=` query parameter that /games/refresh and the login callback redirect with
# (see routers/library.py and routers/auth.py).
# A whitelist (never echoing the parameter back) so a crafted link can only ever show one of our own messages.
NOTICES = {
    "sync_cooldown",
    "sync_busy",
    "steam_unavailable",
    "sync_hid",
    "sync_empty",
    "sync_threshold",
    "login_failed",
    "account_deleted",
    "terms_required",
}

# What happened to the wishlist during "Fetch my games" when it was not a plain success, carried by `?wishlist=` next to `?notice=` (see routers/library.py).
# "unavailable": Steam stopped answering, "unreadable": Steam would not show the list, "truncated": the list was longer than the cap and was cut.
# A whitelist for the same reason as NOTICES.
WISHLIST_OUTCOMES = {"unavailable", "unreadable", "truncated"}


def notice_from_query(request: Request) -> dict:
    """Template context for the `?notice=` / `?wait=` query parameters (see NOTICES).
    Unknown values are ignored."""
    notice = request.query_params.get("notice")
    try:
        wait_minutes = min(max(int(request.query_params.get("wait", "1")), 1), 24 * 60)
    except ValueError:
        wait_minutes = 1
    # `count` is "how many games were hidden" (sync_hid); like `wait`, a number only ever reaches the page as a number.
    try:
        count = min(max(int(request.query_params.get("count", "0")), 0), 1_000_000)
    except ValueError:
        count = 0
    # `broken` is how many of those were locked-in games, i.e. broken promises (sync_hid); same rule as `count`.
    try:
        broken = min(max(int(request.query_params.get("broken", "0")), 0), 1_000_000)
    except ValueError:
        broken = 0
    wishlist = request.query_params.get("wishlist")
    return {
        "notice": notice if notice in NOTICES else None,
        "wait_minutes": wait_minutes,
        "hidden_count": count,
        "broken_count": broken,
        "wishlist_outcome": wishlist if wishlist in WISHLIST_OUTCOMES else None,
    }


async def index_context(db: Session, steamid: str | None) -> dict:
    """Template context for index.html."""
    library = []
    completed: set[int] = set()
    in_folders: set[int] = set()
    display_name = None
    account_id = None
    wishlist: list[dict] = []
    wishlist_fetched = False
    wishlist_prices_stale = False
    folders: list[crud.FolderInfo] = []
    locked_ids: set[int] = set()
    promises = (0, 0)
    if steamid:
        # The wishlist panel is server-rendered like the library (it lists the games before any script runs); wishlist.js only adds the buttons.
        # `fetched` is what tells the two empty states apart: "never fetched" invites a first fetch, "fetched and empty" says so.
        wished = await run_db(crud.get_wishlist_games, db, steamid)
        now = crud.utcnow()
        # Only says whether wishlist.js should ask for fresh prices; the page itself never waits on Steam (routers/wishlist.py).
        wishlist_prices_stale = any(is_stale(game.price_fetched_at, now) for game in wished)
        wishlist = [
            {
                "appid": game.appid,
                "name": game.name,
                "ticked": game.included_in_pick,
                # When Steam says it was wishlisted, as whole seconds since 1970 for the "Added" sort button; None when Steam gave no date.
                # The column is naive UTC, so it is made aware before it is turned into a timestamp.
                "added": int(game.date_added.replace(tzinfo=datetime.timezone.utc).timestamp()) if game.date_added else None,
                **price_parts(game.price_usd_cents, game.price_original_usd_cents, game.price_discount_pct, game.price_discount_ends_at),
            }
            for game in wished
        ]
        wishlist_fetched = await run_db(crud.get_wishlist_fetched_at, db, steamid) is not None
        library = await run_db(crud.get_user_library, db, steamid)
        # The folders panel is server-rendered too (by name, with the number of visible games in each): folders.js takes over from what the page shows.
        folders = await run_db(crud.get_folders, db, steamid)
        completed = await run_db(crud.get_completed_appids, db, steamid)
        locked_ids = {game.appid for game in await run_db(crud.get_locked_games, db, steamid)}
        promises = await run_db(crud.get_promises, db, steamid)
        in_folders = await run_db(crud.get_games_in_folders, db, steamid)
        display_name = await run_db(crud.get_persona_name, db, steamid)
        try:
            account_id = await run_db(crud.ensure_account_id, db, steamid)
        except InvalidToken:
            # A key that cannot read the stored IDs is the operator's problem, and it must not take the whole page down with it:
            # the page simply shows no ID, and this line is the signal.
            # The ID itself (and the SteamID) stay out of the log.
            logger.error("A stored account ID cannot be decrypted: is USER_ID_ENCRYPTION_KEY the key the data was written with?")
    # The list is shown in two blocks: games still in play, then a divider, then the completed ones (each block in the library's alphabetical order).
    # `rank` is the game's place in the whole alphabetical list.
    # The page needs it because it moves a row to the other block the moment "Completed" is toggled, and it cannot sort by name itself:
    # the order comes from Python's casefold() (see crud.get_user_library), which JavaScript does not reproduce.
    ranked = [(game, included, rank) for rank, (game, included) in enumerate(library)]
    # Games the person is locked in with come first in their block (library.js keeps that order when a lock starts or ends).
    ranked_open = sorted((row for row in ranked if row[0].appid not in completed), key=lambda row: (row[0].appid not in locked_ids, row[2]))
    return {
        "steamid": steamid,
        "display_name": display_name,
        # The signed-in user's own ID, shown only to them (see app/account/account_id.py).
        # None when it cannot be shown.
        "account_id": account_id,
        "library": library,
        "library_open": ranked_open,
        "locked_appids": locked_ids,
        "lock_limit": crud.MAX_LOCKED_GAMES,
        "promises_kept": promises[0],
        "promises_broken": promises[1],
        "library_done": [row for row in ranked if row[0].appid in completed],
        "game_count": len(library),
        # The pool is ticked AND not completed (crud.get_user_games), so the counter must say the same.
        "included_count": sum(1 for game, included in library if included and game.appid not in completed and game.appid not in locked_ids),
        "completed_appids": completed,
        "in_folders": in_folders,
        "wishlist": wishlist,
        "wishlist_fetched": wishlist_fetched,
        "wishlist_prices_stale": wishlist_prices_stale,
        "wishlist_ticked_count": sum(1 for game in wishlist if game["ticked"]),
        "wishlist_max": settings.max_wishlist_per_user,
        "folders": folders,
        "folders_max": settings.max_folders_per_user,
        "folder_name_max": crud.FOLDER_NAME_MAX,
    }


def render_index(request: Request, context: dict):
    """Render index.html.
    A page that carries the account ID must not be kept by the browser or any cache in front of the app.

    The ID is a secret (it is what a deletion request has to quote), so it is never allowed into a cache that someone else could read later,
    such as the browser's back/forward cache on a shared computer.
    """
    response = templates.TemplateResponse(request, "index.html", context)
    if context.get("account_id"):
        response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/", response_class=HTMLResponse)
async def index(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    if steamid is None:
        context = {"screenshots": landing_screenshots(), **notice_from_query(request)}
        return templates.TemplateResponse(request, "landing.html", context)
    context = await index_context(db, steamid)
    return render_index(request, {**context, **notice_from_query(request)})


class PickScope(BaseModel):
    """Which part of the library a pick is for.
    `folder_ids`: only the games in these folders (their union).
    Empty or missing means the whole library, as it always was."""

    folder_ids: list[int] = []


@router.post("/randomize")
@limiter.limit(RANDOMIZE_LIMIT)
async def randomize(request: Request, steamid: CurrentSteamId, scope: PickScope | None = None, db: Session = Depends(get_db)):
    """The library's "Pick a game for me": one game at random from the ticked, not completed ones.
    The page shows it in a dialog (static/js/wishlist.js).

    With `folder_ids` (the folders that are open in the Folders panel) the pick is limited to the games of those folders.
    The ticks and "completed" still apply: a folder groups games, it does not override what the person excluded from the pool.

    409 `locked_in` (with `games`, their names) while the person is locked in with as many games as crud.MAX_LOCKED_GAMES allows ("Lock me in"): the pick is refused.
    404 `no_games` if the person has no library yet, 404 `none_included` if they have games but every one is unticked or completed.
    The two are told apart because the first is fixed by fetching and the second by ticking, and the dialog says which.
    With folders, 404 `folder_none_included` means the folders hold games but none can be picked,
    and 404 `folder_not_found` means one of the ids is not the person's (a folder deleted in another tab, say), which the page answers by reading its folders again.
    """
    if steamid is None:
        raise HTTPException(status_code=401, detail="Not logged in")
    # "Lock me in": while the person is locked in with as many games as allowed, the library's pick is refused and the answer names those games.
    # Only the library's pick: the wishlist's "Next I'm buying" is about buying, which cannot be "completed".
    locked = await run_db(crud.get_locked_games, db, steamid)
    if len(locked) >= crud.MAX_LOCKED_GAMES:
        return JSONResponse(status_code=409, content={"detail": "locked_in", "games": [game.name for game in locked]})
    folder_ids = (scope.folder_ids if scope else None) or None
    try:
        games = await run_db(crud.get_user_games, db, steamid, included_only=True, folder_ids=folder_ids)
    except crud.FolderError:
        raise HTTPException(status_code=404, detail="folder_not_found") from None
    if not games:
        if folder_ids:
            raise HTTPException(status_code=404, detail="folder_none_included")
        has_games = bool(await run_db(crud.get_user_games, db, steamid))
        raise HTTPException(status_code=404, detail="none_included" if has_games else "no_games")
    chosen = pick_random_game(games)
    await run_db(achievements.grant, db, steamid, "first_pick")  # "Do I really decide anything?"; a no-op after the first
    return {"appid": chosen.appid, "name": chosen.name}