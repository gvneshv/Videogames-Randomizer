"""Sign-in with Steam (OpenID) and sign-out.
The session cookie holds the SteamID and the id of this sign-in's row (see common.current_steamid)."""

import datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.account.device_label import describe_browser
from app.config import settings
from app.db import crud
from app.db.session import get_db, run_db
from app.ratelimit import AUTH_LIMIT, limiter
from app.routers.common import (
    SESSION_ID_KEY,
    SESSION_STEAMID_KEY,
    SESSION_TERMS_KEY,
    CurrentSteamId,
    form_values,
    refresh_persona_name,
    templates,
)
from app.steam.auth import build_login_redirect_url, verify_login_callback
from app.steam.client import SteamUnavailableError

router = APIRouter()

CALLBACK_PATH = "/auth/steam/callback"

#: The checkbox's name in the sign-in form.
TERMS_FIELD = "accept"


@router.post("/auth/steam/login")
@limiter.limit(AUTH_LIMIT)
async def login(request: Request):  # `request` is required by the rate-limit decorator
    """Start the Steam sign-in, but only for someone who accepted the Terms of Service and the Privacy Policy.

    It is a POST from a form with a required checkbox (templates/index.html) so that pressing the button IS the acceptance,
    and a link or a script cannot skip the box.
    The acceptance travels to the callback in the signed session cookie, because the person leaves our site for Steam in between.
    A browser that has already ticked the box in this session may start again without the field (the "Try again" button on the outage page does).
    """
    accepted = (await form_values(request)).get(TERMS_FIELD) == "1" or request.session.get(SESSION_TERMS_KEY) is True
    if not accepted:
        return RedirectResponse("/?notice=terms_required", status_code=303)
    request.session[SESSION_TERMS_KEY] = True
    redirect_url = build_login_redirect_url(settings.app_base_url, CALLBACK_PATH)
    return RedirectResponse(redirect_url, status_code=303)


@router.get(CALLBACK_PATH)
@limiter.limit(AUTH_LIMIT)
async def steam_callback(request: Request, db: Session = Depends(get_db)):
    # A sign-in that did not start from the form with the ticked box (a typed-in or old address) is refused before Steam is even asked.
    if request.session.get(SESSION_TERMS_KEY) is not True:
        return RedirectResponse("/?notice=terms_required", status_code=303)
    try:
        steamid = await verify_login_callback(dict(request.query_params), f"{settings.app_base_url}{CALLBACK_PATH}")
    except SteamUnavailableError:
        # We could not ask Steam to confirm the login, which is not the same as the login being invalid: say so and offer a retry.
        # 503 (not 200) so monitoring and any cache in front see this as a failure.
        return templates.TemplateResponse(request, "steam_unavailable.html", {"steamid": None}, status_code=503)
    if steamid is None:
        return RedirectResponse("/?notice=login_failed", status_code=303)

    await run_db(crud.get_or_create_user, db, steamid)
    await run_db(crud.record_terms_acceptance, db, steamid)  # the box was ticked (checked above); only the first time is kept
    await run_db(crud.ensure_account_id, db, steamid)  # also how users who signed up before account IDs existed get theirs
    expire_after = datetime.timedelta(seconds=settings.session_max_age_seconds)
    session_id = await run_db(crud.create_session, db, steamid, describe_browser(request.headers.get("user-agent")), expire_after)
    if session_id is None:  # the user vanished between the statements (deleted at this very moment): no login
        return RedirectResponse("/?notice=login_failed", status_code=303)
    await refresh_persona_name(db, steamid)

    # Start from an empty session (this also drops the terms flag: it did its job, and the next sign-in must tick the box again)
    # so nothing from a previous login (another account on a shared browser) can carry over.
    request.session.clear()
    request.session[SESSION_STEAMID_KEY] = steamid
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


@router.post("/logout/others")
async def logout_other_devices(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """Sign out every OTHER device and browser: the user's other sign-in rows go, so every other cookie issued so far is invalid, and this browser stays signed in.
    It used to sign this one out too; that is what "Log out" is for, and a person cleaning up an unknown device should not have to sign in again at once.
    A visitor who is not signed in (or whose cookie is already dead) changes nothing and is sent to the front page.
    The person lands back on the settings page, where the list of sessions now shows only this browser."""
    session_id = request.session.get(SESSION_ID_KEY)
    if steamid is None or not isinstance(session_id, str):
        return RedirectResponse("/", status_code=303)
    await run_db(crud.revoke_other_sessions, db, steamid, session_id)
    return RedirectResponse("/settings", status_code=303)
