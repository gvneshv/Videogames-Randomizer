"""The settings page: the account ID, fetching the library again, the signed-in devices, and deleting the account.

Everything here is about the signed-in person's own account, so a visitor who is not signed in is sent to the main page, and nothing on this page is cached.
Deleting is the one destructive action: it needs the confirmation word typed (not just a click), is rate limited, and ends the session.
Signing out on every device (`POST /logout/all`) and fetching the library (`POST /games/refresh`) are the existing endpoints (routers/auth.py, routers/library.py);
this page only gives them a home.
Signing out ONE device (`POST /settings/devices/{id}/sign-out`) lives here, next to the list it belongs to.
"""

import logging
from urllib.parse import parse_qs

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.account.erase import erase_account
from app.db import crud
from app.db.session import get_db, run_db
from app.ratelimit import DELETE_ACCOUNT_LIMIT, limiter
from app.routers.common import SESSION_ID_KEY, CurrentSteamId, templates

router = APIRouter()
logger = logging.getLogger(__name__)

#: The word a person types to delete their account.
#  Compared without regard to case and surrounding spaces; shown in the template from this same value.
CONFIRMATION_WORD = "delete"

#: The form has one short field; anything longer than this is not our form.
#  (FastAPI's `Form` would need the python-multipart package for one field.)
MAX_FORM_BYTES = 1024


async def typed_confirmation(request: Request) -> str:
    """The `confirmation` field of the plain urlencoded form on the settings page; "" if it is missing, or the body is not what that form sends."""
    body = (await request.body())[:MAX_FORM_BYTES].decode("utf-8", errors="replace")
    return parse_qs(body).get("confirmation", [""])[0]


async def load_account_id(db: Session, steamid: str) -> str | None:
    """The person's own account ID, issued on first use; None if the key cannot read the stored one.

    A key that cannot read the stored IDs is the operator's problem and must not take the page down with it: the page shows no ID, and this log line is the signal.
    The ID itself (and the SteamID) stay out of the log.
    """
    try:
        return await run_db(crud.ensure_account_id, db, steamid)
    except InvalidToken:
        logger.error("A stored account ID cannot be decrypted: is USER_ID_ENCRYPTION_KEY the key the data was written with?")
        return None


@router.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    if steamid is None:
        return RedirectResponse("/", status_code=303)
    context = {
        "steamid": steamid,
        "display_name": await run_db(crud.get_persona_name, db, steamid),
        "account_id": await load_account_id(db, steamid),
        "last_fetched": await run_db(crud.get_last_synced_at, db, steamid),
        "devices": await run_db(crud.list_sessions, db, steamid),
        # Which row is this browser: it is marked "This device" and has no sign-out button (that is what "Log out" on the main page is for).
        "current_session_id": request.session.get(SESSION_ID_KEY),
        "confirmation_word": CONFIRMATION_WORD,
        # A whitelist, like the main page's notices: a crafted link can only ever show one of our own messages.
        "notice": "confirmation_failed" if request.query_params.get("notice") == "confirmation_failed" else None,
    }
    response = templates.TemplateResponse(request, "settings.html", context)
    # The account ID is a secret (a deletion request has to quote it): never let a cache that someone else could read later (the back/forward cache on a shared computer) keep it.
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/settings/devices/{session_id}/sign-out")
async def sign_out_device(session_id: str, request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """Sign one device out of the account.
    Idempotent: an id that is already gone (or is not this person's) simply changes nothing.

    If it is THIS browser's own sign-in, the cookie is cleared as well and the person lands on the main page, exactly like "Log out".
    Only the signed-in person's own rows can be reached: `delete_session` matches the id AND the user.
    """
    if steamid is None:
        return RedirectResponse("/", status_code=303)
    await run_db(crud.delete_session, db, steamid, session_id)
    if session_id == request.session.get(SESSION_ID_KEY):
        request.session.clear()
        return RedirectResponse("/", status_code=303)
    return RedirectResponse("/settings", status_code=303)


@router.post("/settings/delete")
@limiter.limit(DELETE_ACCOUNT_LIMIT)
async def delete_account(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):  # `request`: see app/ratelimit.py
    """Delete the signed-in person's account, library, choices, account ID and wallpaper, then sign them out here.

    The cookies on other devices stop working by themselves: they name a user that no longer exists.
    Backups keep the data for at most the time the policy states.
    A wrong or missing confirmation changes nothing and returns to the settings page with a message.
    """
    if steamid is None:
        return RedirectResponse("/", status_code=303)
    if (await typed_confirmation(request)).strip().lower() != CONFIRMATION_WORD:
        return RedirectResponse("/settings?notice=confirmation_failed", status_code=303)
    await run_db(erase_account, db, steamid)
    request.session.clear()
    return RedirectResponse("/?notice=account_deleted", status_code=303)
