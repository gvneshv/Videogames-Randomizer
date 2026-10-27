"""Sign-in with Steam (OpenID) and sign-out.
The session cookie holds the SteamID and the user's session version (see common.current_steamid)."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.db import crud
from app.db.session import get_db
from app.ratelimit import AUTH_LIMIT, limiter
from app.routers.common import SESSION_STEAMID_KEY, SESSION_VERSION_KEY, CurrentSteamId, refresh_persona_name, templates
from app.steam.auth import build_login_redirect_url, verify_login_callback
from app.steam.client import SteamUnavailableError

router = APIRouter()

CALLBACK_PATH = "/auth/steam/callback"


@router.get("/auth/steam/login")
@limiter.limit(AUTH_LIMIT)
async def login(request: Request):  # `request` is required by the rate-limit decorator
    redirect_url = build_login_redirect_url(settings.app_base_url, CALLBACK_PATH)
    return RedirectResponse(redirect_url)


@router.get(CALLBACK_PATH)
@limiter.limit(AUTH_LIMIT)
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
    await run_in_threadpool(crud.ensure_account_id, db, steamid)  # also how users who signed up before account IDs existed get theirs
    session_version = await run_in_threadpool(crud.get_session_version, db, steamid)
    if session_version is None:  # the user vanished between the two statements (deleted at this very moment): no login
        return RedirectResponse("/?notice=login_failed", status_code=303)
    await refresh_persona_name(db, steamid)

    # Start from an empty session so nothing from a previous login (another account on a shared browser) can carry over.
    request.session.clear()
    request.session[SESSION_STEAMID_KEY] = steamid
    request.session[SESSION_VERSION_KEY] = session_version
    return RedirectResponse("/", status_code=303)


# Both logouts are POST: a GET that changes state can be triggered by any page that embeds an <img> or a link, and the browser prefetches links.
# (With SameSite=Lax cookies a cross-site POST would not carry the session anyway.)
@router.post("/logout")
async def logout(request: Request):
    """Sign out of THIS browser only: the cookie is removed here.
    A copy of it elsewhere keeps working until it expires (see `logout_everywhere` for the remedy)."""
    request.session.clear()
    return RedirectResponse("/", status_code=303)


@router.post("/logout/all")
async def logout_everywhere(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """Sign out on every device and browser: raising the user's session version makes every cookie issued so far invalid."""
    if steamid is not None:
        await run_in_threadpool(crud.bump_session_version, db, steamid)
    request.session.clear()
    return RedirectResponse("/", status_code=303)