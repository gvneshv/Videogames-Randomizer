"""Library endpoints: fetch the user's games and wishlist from Steam (one button, one cooldown), and save the checklist ticks.

Slice 2 added real persistence: the game list lives in the DB keyed by SteamID (the session cookie holds only the SteamID),
so it survives restarts and works across several worker processes.
Slice 3 added the library checklist: POST /games/inclusion saves a batch of ticks/unticks as JSON when the user presses Apply.
Marking a game completed (POST /games/completed) takes it out of the random pool but not out of the list or the wallpaper.
Hiding a game (POST /games/hidden) takes it out of the list, the pool and the wallpaper without deleting anything;
bringing it back is in routers/account_settings.py.
"""

import asyncio
import logging
import math
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.config import settings
from app.achievements import service as achievements
from app.db import crud
from app.db.session import get_db, run_db
from app.ratelimit import COMPLETED_LIMIT, HIDDEN_LIMIT, INCLUSION_LIMIT, LOCK_LIMIT, REFRESH_LIMIT, limiter
from app.routers.common import CurrentSteamId, refresh_persona_name
from app.steam.client import SteamUnavailableError, WishlistAccessError, get_owned_games, get_store_items, get_store_page, get_wishlist

logger = logging.getLogger(__name__)

router = APIRouter()

# At most this many library syncs run at once in THIS worker process; see Settings.max_concurrent_syncs.
# Created at import time, which is fine: since Python 3.10 a Semaphore only binds to an event loop when it actually has to wait.
_sync_slots = asyncio.Semaphore(settings.max_concurrent_syncs)


#: The "rattle" age-rating lookup at completion: at most this many games of one request are asked about, and the completion waits no longer than this for them.
# The page completes one game at a time; the cap is for a hand-made request, and Steam's store endpoint is rate limited.
PEGI_LOOKUPS_PER_REQUEST = 3
PEGI_WAIT_SECONDS = 3.0


class InclusionChanges(BaseModel):
    """Pending checkbox changes from the library UI.
    An appid should appear in at most one list;
    if it appears in both, `exclude` wins."""

    include: list[int] = []
    exclude: list[int] = []


class HiddenChanges(BaseModel):
    """The "Hide" button's request: appids to hide, and (kept for symmetry and for scripts) appids to bring back."""

    hide: list[int] = []
    unhide: list[int] = []


class CompletedChanges(BaseModel):
    """The "Completed" toggle's request: appids to mark completed, and appids to mark not completed (`uncomplete` wins if an appid is in both)."""

    complete: list[int] = []
    uncomplete: list[int] = []


async def _fetch_wishlist(db: Session, steamid: str) -> str | None:
    """Copy the person's Steam wishlist into the database.
    Returns None when it worked, or a short word for what the page should say about it.

    "unavailable": Steam stopped answering (a transient failure, worth a retry), "unreadable": Steam answered but would not show the list (see WishlistAccessError),
    "truncated": it worked, but the list was longer than `max_wishlist_per_user` so only the most recently added games were kept.
    Nothing is stored unless BOTH Steam answers (the list, then the game details) arrived, so a failure leaves the old wishlist exactly as it was.
    Anything else (our bug, a bad API key) is not caught: the caller releases the cooldown and lets it surface.
    """
    try:
        entries = await get_wishlist(steamid, settings.steam_api_key)
        # Only the games that will be stored are asked about: a very long wishlist must not cost a call per fifty games it cannot keep.
        wanted, _truncated = crud.limit_wishlist(entries, settings.max_wishlist_per_user)
        items = await get_store_items([entry.appid for entry in wanted])
        result = await run_db(crud.sync_wishlist, db, steamid, entries, items, cap=settings.max_wishlist_per_user)
    except SteamUnavailableError:
        return "unavailable"
    except WishlistAccessError as error:
        # WARNING, not ERROR: with a good key this is usually the person's privacy setting, which is not our bug. With a bad one it is, and the number tells which.
        logger.warning("Steam would not show a wishlist (eresult %s)", error.eresult)
        return "unreadable"
    return "truncated" if result.truncated else None


async def _notice_young_rating(db: Session, steamid: str, appids: list[int]) -> None:
    """Award "rattle" for a just-completed game whose age rating is not stored yet (stored ratings are counted by achievements.counters).

    A rating is stored only once somebody has opened the game's card, so without this most completions would never be noticed.
    Best effort: get_store_page never raises, and a slow Steam is abandoned after PEGI_WAIT_SECONDS; the completion is already saved by then.
    The answer is not stored (a card row needs more than the store page gives), only the badge it earns.
    The wait happens before the reply on purpose: the page reads the achievements right after it, so the notice appears with the completion.
    """
    if not appids or await run_db(achievements.holds, db, steamid, "rattle"):
        return
    unrated = await run_db(achievements.completed_without_rating, db, steamid, appids)
    if not unrated:
        return
    try:
        async with asyncio.timeout(PEGI_WAIT_SECONDS):
            pages = await asyncio.gather(*(get_store_page(appid) for appid in unrated[:PEGI_LOOKUPS_PER_REQUEST]))
    except TimeoutError:
        return
    if any(page is not None and page["pegi"] in achievements.YOUNG_PEGI for page in pages):
        await run_db(achievements.award, db, steamid, {"rattle": 1})


@router.post("/games/refresh")
@limiter.limit(REFRESH_LIMIT)
async def refresh_games(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):  # `request`: see app/ratelimit.py
    """Fetch the user's library AND wishlist from Steam and merge them into the DB.
    This is the one "Fetch my games" button.

    Guarded three ways, because this is the one expensive endpoint (see docs/ARCHITECTURE.md, section 5):
    a per-process cap on simultaneous syncs, a per-user cooldown, and Steam failures that don't burn the user's cooldown.
    A per-IP rate limit (app/ratelimit.py) sits in front of all three.
    Every outcome redirects back to the index page; the reason is carried in `?notice=` (the library) and `?wishlist=` (the wishlist) and shown there.

    The library comes first and is the part that matters: if Steam does not answer for it, nothing else is tried and nothing is stored.
    Once it is stored, the wishlist is a second step that can fail on its own without undoing the first (the page says so).
    The cooldown is kept after a wishlist that Steam would not show ("unreadable": asking again straight away gets the same answer)
    and given back after a Steam outage, so the person can retry at once.
    """
    if steamid is None:
        return RedirectResponse("/", status_code=303)

    # Refuse instead of queueing: a queued request holds a connection and a user's attention for no benefit.
    # No await sits between locked() and the `async with` below, so no other request can take the last slot in between.
    if _sync_slots.locked():
        return RedirectResponse("/?notice=sync_busy", status_code=303)

    async with _sync_slots:
        claim = await run_db(crud.claim_sync, db, steamid, settings.sync_cooldown_seconds)
        if not claim.granted:
            await run_db(achievements.count_cooldown_hit, db, steamid)  # the fifth press earns "Yes, I'm special"; the notice itself never changes
            wait_minutes = math.ceil(claim.retry_after / 60)
            return RedirectResponse(f"/?notice=sync_cooldown&wait={wait_minutes}", status_code=303)

        try:
            owned_games = await get_owned_games(steamid, settings.steam_api_key)
            result = await run_db(
                crud.sync_library,
                db,
                steamid,
                owned_games,
                max_share=settings.sync_hide_max_share,
                free_allowance=settings.sync_hide_free_allowance,
            )
        except SteamUnavailableError:
            await run_db(crud.release_sync_claim, db, steamid, claim)
            return RedirectResponse("/?notice=steam_unavailable", status_code=303)
        except Exception:
            # Our bug or a bad API key, not the user's doing: don't make them wait out the cooldown for it either.
            await run_db(crud.release_sync_claim, db, steamid, claim)
            raise

        try:
            wishlist_outcome = await _fetch_wishlist(db, steamid)
        except Exception:
            await run_db(crud.release_sync_claim, db, steamid, claim)
            raise
        if wishlist_outcome == "unavailable":
            await run_db(crud.release_sync_claim, db, steamid, claim)

    # Outside the slot: it is one cheap best-effort call and shouldn't hold a sync slot while it waits on Steam.
    await refresh_persona_name(db, steamid)
    # Say so when the sync did something beyond adding games: hiding must never happen silently, and a skipped hide explains why a gone game is still listed.
    params: dict[str, str | int] = {}
    if result.hidden:
        params = {"notice": "sync_hid", "count": result.hidden}
        # A locked game that Steam no longer lists was a broken promise: the message says so (the lock is gone, so the person would otherwise wonder why).
        if result.broken:
            params["broken"] = result.broken
    elif result.skipped == "empty":
        params = {"notice": "sync_empty"}
    elif result.skipped == "threshold":
        params = {"notice": "sync_threshold"}
    if wishlist_outcome:
        params["wishlist"] = wishlist_outcome
    return RedirectResponse(f"/?{urlencode(params)}" if params else "/", status_code=303)


@router.post("/games/inclusion")
@limiter.limit(INCLUSION_LIMIT)
async def update_inclusion(request: Request, changes: InclusionChanges, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """Apply a batch of include/exclude changes for the logged-in user.

    Returns the new pool size so the page can refresh its counter from the source of truth instead of guessing.
    """
    if steamid is None:
        raise HTTPException(status_code=401, detail="Not logged in")

    updated = await run_db(crud.set_included, db, steamid, changes.include, True)
    updated += await run_db(crud.set_included, db, steamid, changes.exclude, False)
    pool_size = await run_db(crud.count_included, db, steamid)
    return {"updated": updated, "pool_size": pool_size}


@router.post("/games/completed")
@limiter.limit(COMPLETED_LIMIT)
async def update_completed(request: Request, changes: CompletedChanges, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """Mark games completed or not for the logged-in user.
    A completed game leaves the random pool (whatever its tick) but stays in the list and on the wallpaper.

    Returns the new pool size, from the source of truth, like /games/inclusion.
    A game the person was locked in with ("Lock me in") ends its lock by being completed, and that counts as a kept promise:
    `released` lists those games and `kept` is the new total, so the page can drop their lock mark and update its tally.
    """
    if steamid is None:
        raise HTTPException(status_code=401, detail="Not logged in")

    # The locks end first, while the games still count as "in play": the completion that follows is what the promise was about.
    released = await run_db(crud.release_kept, db, steamid, changes.complete)
    updated = await run_db(crud.set_completed, db, steamid, changes.complete, True)
    # A completion that was a kept promise and is now taken back is a betrayal: checked before the flag goes back, while the game still counts as completed.
    if await run_db(crud.take_back_kept, db, steamid, changes.uncomplete):
        await run_db(achievements.dishonour, db, steamid)
    updated += await run_db(crud.set_completed, db, steamid, changes.uncomplete, False)
    pool_size = await run_db(crud.count_included, db, steamid)
    kept, _broken = await run_db(crud.get_promises, db, steamid)
    await _notice_young_rating(db, steamid, changes.complete)
    return {"updated": updated, "pool_size": pool_size, "released": released, "kept": kept}


@router.post("/games/{appid}/lock")
@limiter.limit(LOCK_LIMIT)
async def lock_game(request: Request, appid: int, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """"Lock me in": promise to finish this game before the randomizer can be used again (crud.lock_in has the rules).
    404 `not_found` (not one of the person's visible games), 409 `completed`, `already_locked` or `lock_full` (as many locks as crud.MAX_LOCKED_GAMES allows).
    """
    if steamid is None:
        raise HTTPException(status_code=401, detail="Not logged in")
    try:
        await run_db(crud.lock_in, db, steamid, appid)
    except crud.LockError as error:
        raise HTTPException(status_code=404 if error.code == "not_found" else 409, detail=error.code) from None
    return {"locked": [game.appid for game in await run_db(crud.get_locked_games, db, steamid)]}


@router.delete("/games/{appid}/lock")
@limiter.limit(LOCK_LIMIT)
async def break_game_lock(request: Request, appid: int, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """"Break my promise": end the lock without completing the game; it is counted as broken.
    404 `not_locked` when the game was not locked."""
    if steamid is None:
        raise HTTPException(status_code=401, detail="Not logged in")
    if not await run_db(crud.break_lock, db, steamid, appid):
        raise HTTPException(status_code=404, detail="not_locked")
    _kept, broken = await run_db(crud.get_promises, db, steamid)
    return {"broken": broken}


@router.post("/games/hidden")
@limiter.limit(HIDDEN_LIMIT)
async def update_hidden(request: Request, changes: HiddenChanges, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """Hide (and/or bring back) games for the logged-in user. `unhide` wins if an appid is in both lists.

    Returns the new pool size and library size so the page can refresh its counters from the source of truth, like /games/inclusion.
    Hiding a game the person is locked in with breaks that promise, so `broken` is the new total of broken promises and the page updates its tally.
    """
    if steamid is None:
        raise HTTPException(status_code=401, detail="Not logged in")

    updated = await run_db(crud.set_hidden, db, steamid, changes.hide, True)
    updated += await run_db(crud.set_hidden, db, steamid, changes.unhide, False)
    pool_size = await run_db(crud.count_included, db, steamid)
    library_size = await run_db(crud.count_visible, db, steamid)
    _kept, broken = await run_db(crud.get_promises, db, steamid)
    return {"updated": updated, "pool_size": pool_size, "library_size": library_size, "broken": broken}