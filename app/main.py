"""MVP slice 2: adds real persistence (SQLAlchemy) in place of the in-memory, per-process game cache from slice 1.

The session cookie still holds only the SteamID - the actual game list now lives in the DB, keyed by that SteamID,
so it survives restarts and works correctly across multiple worker processes.
"""

from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware

from app import crud
from app.config import settings
from app.db import get_db
from app.randomizer import pick_random_game
from app.steam_auth import build_login_redirect_url, verify_login_callback
from app.steam_client import get_owned_games

app = FastAPI()
app.add_middleware(SessionMiddleware, secret_key=settings.session_secret_key)
templates = Jinja2Templates(directory="app/templates")

CALLBACK_PATH = "/auth/steam/callback"


@app.get("/", response_class=HTMLResponse)
async def index(request: Request, db: Session = Depends(get_db)):
    steamid = request.session.get("steamid")
    game_count = 0
    if steamid:
        games = await run_in_threadpool(crud.get_user_games, db, steamid)
        game_count = len(games)
    return templates.TemplateResponse(
        request,
        "index.html",
        {"steamid": steamid, "game_count": game_count},
    )


@app.get("/auth/steam/login")
async def login():
    redirect_url = build_login_redirect_url(settings.app_base_url, CALLBACK_PATH)
    return RedirectResponse(redirect_url)


@app.get(CALLBACK_PATH)
async def steam_callback(request: Request, db: Session = Depends(get_db)):
    steamid = await verify_login_callback(dict(request.query_params))
    if steamid is None:
        return RedirectResponse("/?error=login_failed")

    await run_in_threadpool(crud.get_or_create_user, db, steamid)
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
    return RedirectResponse("/", status_code=303)


@app.post("/randomize", response_class=HTMLResponse)
async def randomize(request: Request, db: Session = Depends(get_db)):
    steamid = request.session.get("steamid")
    games = []
    if steamid:
        games = await run_in_threadpool(crud.get_user_games, db, steamid, included_only=True)

    if not games:
        return templates.TemplateResponse(
            request,
            "index.html",
            {"steamid": steamid, "game_count": len(games), "error": "no_games"},
        )

    chosen = pick_random_game(games)
    return templates.TemplateResponse(request, "result.html", {"game": chosen})
