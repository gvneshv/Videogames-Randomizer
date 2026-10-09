"""MVP slice 2: adds real persistence (SQLAlchemy) in place of the in-memory, per-process game cache from slice 1.

The session cookie still holds only the SteamID - the actual game list now lives in the DB, keyed by that SteamID,
so it survives restarts and works correctly across multiple worker processes.

Slice 3 adds the library checklist: the index page lists every owned game with a checkbox (included_in_random),
and POST /games/inclusion saves a batch of ticks/unticks as JSON when the user presses Apply.

Slice 4 reworks the page into a panel layout (library list beside the main panel),
adds search and select/deselect all to the checklist, and shows the user's Steam display name instead of the raw SteamID.
"""

import asyncio
import logging
import math

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from app.db import crud
from app.config import settings
from app.db.session import get_db
from app.randomizer import pick_random_game
from app.steam.auth import build_login_redirect_url, verify_login_callback
from app.steam.client import SteamUnavailableError, get_owned_games, get_persona_name

app = FastAPI()
app.add_middleware(SessionMiddleware, secret_key=settings.session_secret_key)
# Fonts, CSS and JS.
# Path is relative to the working directory (like the templates below), so run from the project root.
app.mount("/static", StaticFiles(directory="app/static"), name="static")
templates = Jinja2Templates(directory="app/templates")
# Available in every template as {{ site_name }}; see Settings.site_name.
templates.env.globals["site_name"] = settings.site_name

CALLBACK_PATH = "/auth/steam/callback"

# httpx logs every request URL at INFO level, and Steam's Web API carries our API key in the URL's query string,
# so any deployment that turns INFO logging on (a common default) would write the key to its logs on every sync.
# WARNING still reports real problems.
logging.getLogger("httpx").setLevel(logging.WARNING)

# At most this many library syncs run at once in THIS worker process; see Settings.max_concurrent_syncs.
# Created at import time, which is fine: since Python 3.10 a Semaphore only binds to an event loop when it actually has to wait.
_sync_slots = asyncio.Semaphore(settings.max_concurrent_syncs)

# One-line messages shown on the index page, selected by the `?notice=` query parameter that /games/refresh redirects with.
# A whitelist (never echoing the parameter back) so a crafted link can only ever show one of our own messages.
NOTICES = {"sync_cooldown", "sync_busy", "steam_unavailable"}


class InclusionChanges(BaseModel):
    """Pending checkbox changes from the library UI.
    An appid should appear in at most one list;
    if it appears in both, `exclude` wins."""

    include: list[int] = []
    exclude: list[int] = []


async def _refresh_persona_name(db: Session, steamid: str) -> None:
    """Fetch and store the user's current display name. Best-effort: if Steam doesn't answer, the old name (or none) stays."""
    name = await get_persona_name(steamid, settings.steam_api_key)
    if name:
        await run_in_threadpool(crud.set_persona_name, db, steamid, name)


def _notice_from_query(request: Request) -> dict:
    """Template context for the `?notice=` / `?wait=` query parameters (see NOTICES).
    Unknown values are ignored."""
    notice = request.query_params.get("notice")
    try:
        wait_minutes = min(max(int(request.query_params.get("wait", "1")), 1), 24 * 60)
    except ValueError:
        wait_minutes = 1
    return {"notice": notice if notice in NOTICES else None, "wait_minutes": wait_minutes}


async def _index_context(db: Session, steamid: str | None) -> dict:
    """Template context shared by every response that renders index.html.

    The randomize error path needs the full library too: if the user has unticked everything,
    the page that says "nothing to pick from" must still show the checklist, or they'd have no way to fix it.
    """
    library = []
    display_name = None
    if steamid:
        library = await run_in_threadpool(crud.get_user_library, db, steamid)
        display_name = await run_in_threadpool(crud.get_persona_name, db, steamid)
    return {
        "steamid": steamid,
        "display_name": display_name,
        "library": library,
        "game_count": len(library),
        "included_count": sum(1 for _, included in library if included),
    }


@app.get("/", response_class=HTMLResponse)
async def index(request: Request, db: Session = Depends(get_db)):
    steamid = request.session.get("steamid")
    context = await _index_context(db, steamid)
    return templates.TemplateResponse(request, "index.html", {**context, **_notice_from_query(request)})


@app.exception_handler(StarletteHTTPException)
async def themed_404(request: Request, exc: StarletteHTTPException):
    """Show the themed 404 page when a person navigates to a missing page;
    everything else keeps FastAPI's default handling.

    Two things deliberately keep the default JSON response: requests that don't ask for HTML (fetch() calls, API clients),
    and missing files under /static (a broken font or script URL should not come back as an HTML page).
    """
    is_page_miss = exc.status_code == 404 and not request.url.path.startswith("/static/")
    if is_page_miss and "text/html" in request.headers.get("accept", ""):
        return templates.TemplateResponse(request, "404.html", {"steamid": request.session.get("steamid")}, status_code=404)
    return await http_exception_handler(request, exc)


@app.get("/auth/steam/login")
async def login():
    redirect_url = build_login_redirect_url(settings.app_base_url, CALLBACK_PATH)
    return RedirectResponse(redirect_url)


@app.get(CALLBACK_PATH)
async def steam_callback(request: Request, db: Session = Depends(get_db)):
    try:
        steamid = await verify_login_callback(dict(request.query_params), f"{settings.app_base_url}{CALLBACK_PATH}")
    except SteamUnavailableError:
        # We could not ask Steam to confirm the login, which is not the same as the login being invalid: say so and offer a retry.
        # 503 (not 200) so monitoring and any cache in front see this as a failure.
        return templates.TemplateResponse(request, "steam_unavailable.html", {"steamid": None}, status_code=503)
    if steamid is None:
        return RedirectResponse("/?error=login_failed")

    await run_in_threadpool(crud.get_or_create_user, db, steamid)
    await _refresh_persona_name(db, steamid)
    request.session["steamid"] = steamid
    return RedirectResponse("/")


@app.get("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/")


@app.post("/games/refresh")
async def refresh_games(request: Request, db: Session = Depends(get_db)):
    """Fetch the user's library from Steam and merge it into the DB.

    Guarded three ways, because this is the one expensive endpoint (see docs/ARCHITECTURE.md, section 5):
    a per-process cap on simultaneous syncs, a per-user cooldown, and Steam failures that don't burn the user's cooldown.
    Every outcome redirects back to the index page; the reason is carried in `?notice=` and shown there.
    """
    steamid = request.session.get("steamid")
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
    await _refresh_persona_name(db, steamid)
    return RedirectResponse("/", status_code=303)


@app.post("/randomize", response_class=HTMLResponse)
async def randomize(request: Request, db: Session = Depends(get_db)):
    steamid = request.session.get("steamid")
    games = []
    if steamid:
        games = await run_in_threadpool(crud.get_user_games, db, steamid, included_only=True)

    if not games:
        context = await _index_context(db, steamid)
        # "no_games": nothing synced yet. "none_included": games exist but every one is unticked.
        error = "none_included" if context["game_count"] else "no_games"
        return templates.TemplateResponse(request, "index.html", {**context, "error": error})

    chosen = pick_random_game(games)
    return templates.TemplateResponse(request, "result.html", {"game": chosen})


@app.post("/games/inclusion")
async def update_inclusion(changes: InclusionChanges, request: Request, db: Session = Depends(get_db)):
    """Apply a batch of include/exclude changes for the logged-in user.

    Returns the new pool size so the page can refresh its counter from the source of truth instead of guessing.
    """
    steamid = request.session.get("steamid")
    if steamid is None:
        raise HTTPException(status_code=401, detail="Not logged in")

    updated = await run_in_threadpool(crud.set_included, db, steamid, changes.include, True)
    updated += await run_in_threadpool(crud.set_included, db, steamid, changes.exclude, False)
    pool_size = await run_in_threadpool(crud.count_included, db, steamid)
    return {"updated": updated, "pool_size": pool_size}