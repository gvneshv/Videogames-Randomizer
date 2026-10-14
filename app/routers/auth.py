"""Sign-in with Steam (OpenID) and sign-out.
The session cookie holds only the SteamID."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.db import crud
from app.db.session import get_db
from app.routers.common import refresh_persona_name, templates
from app.steam.auth import build_login_redirect_url, verify_login_callback
from app.steam.client import SteamUnavailableError

router = APIRouter()

CALLBACK_PATH = "/auth/steam/callback"


@router.get("/auth/steam/login")
async def login():
    redirect_url = build_login_redirect_url(settings.app_base_url, CALLBACK_PATH)
    return RedirectResponse(redirect_url)


@router.get(CALLBACK_PATH)
async def steam_callback(request: Request, db: Session = Depends(get_db)):
    try:
        steamid = await verify_login_callback(dict(request.query_params), f"{settings.app_base_url}{CALLBACK_PATH}")
    except SteamUnavailableError:
        # We could not ask Steam to confirm the login, which is not the same as the login being invalid: say so and offer a retry.
        # 503 (not 200) so monitoring and any cache in front see this as a failure.
        return templates.TemplateResponse(request, "steam_unavailable.html", {"steamid": None}, status_code=503)
    if steamid is None:
        return RedirectResponse("/?notice=login_failed", status_code=303)

    await run_in_threadpool(crud.get_or_create_user, db, steamid)
    await refresh_persona_name(db, steamid)
    request.session["steamid"] = steamid
    return RedirectResponse("/", status_code=303)


@router.get("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/")