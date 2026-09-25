"""MVP slice: Steam login -> fetch owned games -> pick one at random.

No database yet.
Fetched game lists live in an in-memory, per-process cache keyed by SteamID (see `_games_cache` below) — this is intentionally throwaway state for this slice;
persistence arrives in the next one.
The session cookie itself only holds the SteamID, since a full game list can easily exceed the ~4KB browser cookie limit.
"""

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from app.config import settings
from app.randomizer import pick_random_game
from app.steam_auth import build_login_redirect_url, verify_login_callback
from app.steam_client import Game, get_owned_games

app = FastAPI()
app.add_middleware(SessionMiddleware, secret_key=settings.session_secret_key)
templates = Jinja2Templates(directory="app/templates")

CALLBACK_PATH = "/auth/steam/callback"

# Per-process cache: steamid -> games.
# Lost on restart;
# fine for this slice.
_games_cache: dict[str, list[Game]] = {}


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    steamid = request.session.get("steamid")
    games = _games_cache.get(steamid, []) if steamid else []
    return templates.TemplateResponse(
        request,
        "index.html",
        {"steamid": steamid, "game_count": len(games)},
    )


@app.get("/auth/steam/login")
async def login():
    redirect_url = build_login_redirect_url(settings.app_base_url, CALLBACK_PATH)
    return RedirectResponse(redirect_url)


@app.get(CALLBACK_PATH)
async def steam_callback(request: Request):
    steamid = await verify_login_callback(dict(request.query_params))
    if steamid is None:
        return RedirectResponse("/?error=login_failed")

    request.session["steamid"] = steamid
    return RedirectResponse("/")


@app.get("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/")


@app.post("/games/refresh")
async def refresh_games(request: Request):
    steamid = request.session.get("steamid")
    if steamid is None:
        return RedirectResponse("/", status_code=303)

    games = await get_owned_games(steamid, settings.steam_api_key)
    _games_cache[steamid] = games
    return RedirectResponse("/", status_code=303)


@app.post("/randomize", response_class=HTMLResponse)
async def randomize(request: Request):
    steamid = request.session.get("steamid")
    games = _games_cache.get(steamid, []) if steamid else []

    if not games:
        return templates.TemplateResponse(
            request,
            "index.html",
            {"steamid": steamid, "game_count": 0, "error": "no_games"},
        )

    chosen = pick_random_game(games)
    return templates.TemplateResponse(request, "result.html", {"game": chosen})
