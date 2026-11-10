"""Sign-in with Steam (OpenID) and sign-out.
The session cookie holds the SteamID, the user's session version and the id of this sign-in's row (see common.current_steamid)."""

import datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.account.device_label import describe_browser
from app.config import settings
from app.db import crud
from app.db.session import get_db, run_db
from app.ratelimit import AUTH_LIMIT, limiter
from app.routers.common import SESSION_ID_KEY, SESSION_STEAMID_KEY, SESSION_VERSION_KEY, CurrentSteamId, refresh_persona_name, templates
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

    await run_db(crud.get_or_create_user, db, steamid)
    await run_db(crud.ensure_account_id, db, steamid)  # also how users who signed up before account IDs existed get theirs
    session_version = await run_db(crud.get_session_version, db, steamid)
    expire_after = datetime.timedelta(seconds=settings.session_max_age_seconds)
    session_id = await run_db(crud.create_session, db, steamid, describe_browser(request.headers.get("user-agent")), expire_after)
    if session_version is None or session_id is None:  # the user vanished between the statements (deleted at this very moment): no login
        return RedirectResponse("/?notice=login_failed", status_code=303)
    await refresh_persona_name(db, steamid)

    # Start from an empty session so nothing from a previous login (another account on a shared browser) can carry over.
    request.session.clear()
    request.session[SESSION_STEAMID_KEY] = steamid
    request.session[SESSION_VERSION_KEY] = session_version
    request.session[SESSION_ID_KEY] = session_id
    return RedirectResponse("/", status_code=303)


# Both logouts are POST: a GET that changes state can be triggered by any page that embeds an <img> or a link, and the browser prefetches links.
# (With SameSite=Lax cookies a cross-site POST would not carry the session anyway.)
@router.post("/logout")
async def logout(request: Request, db: Session = Depends(get_db)):
    """Sign out of THIS browser: the cookie is removed here and its sign-in row is deleted,
    so a copy of the cookie elsewhere stops working too (and the device does not linger in the settings list).
    The cookie is signed, so its steamid and sid can be trusted without the full login check; `delete_session` only deletes a row that belongs to that steamid anyway."""
    steamid, session_id = request.session.get(SESSION_STEAMID_KEY), request.session.get(SESSION_ID_KEY)
    if isinstance(steamid, str) and isinstance(session_id, str):
        await run_db(crud.delete_session, db, steamid, session_id)
    request.session.clear()
    return RedirectResponse("/", status_code=303)


@router.post("/logout/all")
async def logout_everywhere(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """Sign out on every device and browser: every sign-in row goes and the user's session version is raised, so every cookie issued so far is invalid."""
    if steamid is not None:
        await run_db(crud.revoke_all_sessions, db, steamid)
    request.session.clear()
    return RedirectResponse("/", status_code=303)
