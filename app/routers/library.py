"""Library endpoints: fetch the user's games from Steam, and save the checklist ticks.

Slice 2 added real persistence: the game list lives in the DB keyed by SteamID (the session cookie holds only the SteamID),
so it survives restarts and works across several worker processes.
Slice 3 added the library checklist: POST /games/inclusion saves a batch of ticks/unticks as JSON when the user presses Apply.
"""

import asyncio
import math

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.db import crud
from app.db.session import get_db
from app.ratelimit import INCLUSION_LIMIT, REFRESH_LIMIT, limiter
from app.routers.common import CurrentSteamId, refresh_persona_name
from app.steam.client import SteamUnavailableError, get_owned_games

router = APIRouter()

# At most this many library syncs run at once in THIS worker process; see Settings.max_concurrent_syncs.
# Created at import time, which is fine: since Python 3.10 a Semaphore only binds to an event loop when it actually has to wait.
_sync_slots = asyncio.Semaphore(settings.max_concurrent_syncs)


class InclusionChanges(BaseModel):
    """Pending checkbox changes from the library UI.
    An appid should appear in at most one list;
    if it appears in both, `exclude` wins."""

    include: list[int] = []
    exclude: list[int] = []


@router.post("/games/refresh")
@limiter.limit(REFRESH_LIMIT)
async def refresh_games(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):  # `request`: see app/ratelimit.py
    """Fetch the user's library from Steam and merge it into the DB.

    Guarded three ways, because this is the one expensive endpoint (see docs/ARCHITECTURE.md, section 5):
    a per-process cap on simultaneous syncs, a per-user cooldown, and Steam failures that don't burn the user's cooldown.
    A per-IP rate limit (app/ratelimit.py) sits in front of all three.
    Every outcome redirects back to the index page; the reason is carried in `?notice=` and shown there.
    """
    if steamid is None:
        return RedirectResponse("/", status_code=303)

    # Refuse instead of queueing: a queued request holds a connection and a user's attention for no benefit.
    # No await sits between locked() and the `async with` below, so no other request can take the last slot in between.
    if _sync_slots.locked():
        return RedirectResponse("/?notice=sync_busy", status_code=303)

    async with _sync_slots:
        claim = await run_in_threadpool(crud.claim_sync, db, steamid, settings.sync_cooldown_seconds)
        if not claim.granted:
            wait_minutes = math.ceil(claim.retry_after / 60)
            return RedirectResponse(f"/?notice=sync_cooldown&wait={wait_minutes}", status_code=303)

        try:
            owned_games = await get_owned_games(steamid, settings.steam_api_key)
            await run_in_threadpool(crud.upsert_owned_games, db, steamid, owned_games)
        except SteamUnavailableError:
            await run_in_threadpool(crud.release_sync_claim, db, steamid, claim)
            return RedirectResponse("/?notice=steam_unavailable", status_code=303)
        except Exception:
            # Our bug or a bad API key, not the user's doing: don't make them wait out the cooldown for it either.
            await run_in_threadpool(crud.release_sync_claim, db, steamid, claim)
            raise

    # Outside the slot: it is one cheap best-effort call and shouldn't hold a sync slot while it waits on Steam.
    await refresh_persona_name(db, steamid)
    return RedirectResponse("/", status_code=303)


@router.post("/games/inclusion")
@limiter.limit(INCLUSION_LIMIT)
async def update_inclusion(request: Request, changes: InclusionChanges, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """Apply a batch of include/exclude changes for the logged-in user.

    Returns the new pool size so the page can refresh its counter from the source of truth instead of guessing.
    """
    if steamid is None:
        raise HTTPException(status_code=401, detail="Not logged in")

    updated = await run_in_threadpool(crud.set_included, db, steamid, changes.include, True)
    updated += await run_in_threadpool(crud.set_included, db, steamid, changes.exclude, False)
    pool_size = await run_in_threadpool(crud.count_included, db, steamid)
    return {"updated": updated, "pool_size": pool_size}