"""MVP slice 2: adds real persistence (SQLAlchemy) in place of the in-memory, per-process game cache from slice 1.

The session cookie still holds only the SteamID - the actual game list now lives in the DB, keyed by that SteamID,
so it survives restarts and works correctly across multiple worker processes.

Slice 3 adds the library checklist: the index page lists every owned game with a checkbox (included_in_random),
and POST /games/inclusion saves a batch of ticks/unticks as JSON when the user presses Apply.

Slice 4 reworks the page into a panel layout (library list beside the main panel),
adds search and select/deselect all to the checklist, and shows the user's Steam display name instead of the raw SteamID.
"""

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

from app import crud
from app.config import settings
from app.db import get_db
from app.randomizer import pick_random_game
from app.steam_auth import build_login_redirect_url, verify_login_callback
from app.steam_client import get_owned_games, get_persona_name

app = FastAPI()
app.add_middleware(SessionMiddleware, secret_key=settings.session_secret_key)
# Fonts, CSS and JS.
# Path is relative to the working directory (like the templates below), so run from the project root.
app.mount("/static", StaticFiles(directory="app/static"), name="static")
templates = Jinja2Templates(directory="app/templates")
# Available in every template as {{ site_name }}; see Settings.site_name.
templates.env.globals["site_name"] = settings.site_name

CALLBACK_PATH = "/auth/steam/callback"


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
    return templates.TemplateResponse(request, "index.html", context)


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
    steamid = await verify_login_callback(dict(request.query_params), f"{settings.app_base_url}{CALLBACK_PATH}")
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
    steamid = request.session.get("steamid")
    if steamid is None:
        return RedirectResponse("/", status_code=303)

    owned_games = await get_owned_games(steamid, settings.steam_api_key)
    await run_in_threadpool(crud.upsert_owned_games, db, steamid, owned_games)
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