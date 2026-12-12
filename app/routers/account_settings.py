"""The settings page: fetching the library again, the active sessions, the wallpaper, and deleting the account.

The name and the account ID are not here: the main page already shows them, and a second copy would only be a second place to keep secret.
Everything here is about the signed-in person's own account, so a visitor who is not signed in is sent to the main page, and nothing on this page is cached.
Deleting is the one destructive action: it needs the confirmation word typed (not just a click), is rate limited, and ends the session.
Logging out the other devices (`POST /logout/others`) and fetching the library (`POST /games/refresh`) are the existing endpoints (routers/auth.py, routers/library.py);
this page only gives them a home.
The wallpaper card is shown here; making, switching and downloading it are in routers/wallpaper.py.
Bringing back a hidden game (`POST /settings/hidden/unhide`) is here, next to the list it belongs to; hiding one is `POST /games/hidden` (routers/library.py).
Signing out ONE device (`POST /settings/devices/{id}/sign-out`) lives here, next to the list it belongs to.
"""

import datetime
import math
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.account.erase import erase_account
from app.db import crud
from app.db.models import UserSession
from app.db.session import get_db, run_db
from app.ratelimit import DELETE_ACCOUNT_LIMIT, HIDDEN_LIMIT, limiter
from app.routers.common import SESSION_ID_KEY, CurrentSteamId, form_values, templates
from app.wallpaper.storage import cooldown_remaining, wallpaper_version

router = APIRouter()

#: The messages `?notice=` may ask this page to show (a whitelist, so a crafted link can only ever show one of our own).
#  The wallpaper ones are sent by routers/wallpaper.py.
SETTINGS_NOTICES = {"confirmation_failed", "wallpaper_failed", "wallpaper_busy", "wallpaper_no_games", "wallpaper_cooldown"}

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


def current_device_first(devices: list[UserSession], current_session_id: object) -> list[UserSession]:
    """The list as the page shows it: this browser's own sign-in on top, then the others, most recently used first.

    `devices` arrives newest-use first (`crud.list_sessions`); the sort is stable, so that order is kept within the two groups.
    `current_session_id` is whatever the cookie holds (a string for a real login).
    """
    return sorted(devices, key=lambda device: device.id != current_session_id)


@router.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    if steamid is None:
        return RedirectResponse("/", status_code=303)
    current_session_id = request.session.get(SESSION_ID_KEY)
    context = {
        "steamid": steamid,
        "last_fetched": await run_db(crud.get_last_synced_at, db, steamid),
        # Which row is this browser: it is marked "This device", listed first, and has no sign-out button (that is what "Log out" on the main page is for).
        "devices": current_device_first(await run_db(crud.list_sessions, db, steamid), current_session_id),
        "current_session_id": current_session_id,
        "confirmation_word": CONFIRMATION_WORD,
        # The games the person (or a sync) hid, by name: the "Hidden games" pop-up lists them, each with an Unhide button.
        "hidden_games": await run_db(crud.get_hidden_games, db, steamid),
        # None = no wallpaper made yet (the file decides);
        # the number goes into the background's address (routers/wallpaper.py) so a new picture is never shown from an old cache.
        "wallpaper_version": wallpaper_version(steamid),
        "use_wallpaper": bool(getattr(request.state, "use_wallpaper", False)),
        # Whole hours (rounded up, at least 1) until a new one may be made; 0 = now. While it is above 0 the page offers no "create" button.
        "wallpaper_wait_hours": math.ceil(cooldown_remaining(steamid) / datetime.timedelta(hours=1)),
        # A whitelist, like the main page's notices: a crafted link can only ever show one of our own messages.
        "notice": request.query_params.get("notice") if request.query_params.get("notice") in SETTINGS_NOTICES else None,
    }
    response = templates.TemplateResponse(request, "settings.html", context)
    # The page carries the ids of the person's sign-ins (in the sign-out forms):
    # never let a cache that someone else could read later (the back/forward cache on a shared computer) keep it.
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/settings/devices/{session_id}/sign-out")
async def sign_out_device(session_id: str, request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """Sign one device out of the account.
    Idempotent: an id that is already gone (or is not this person's) simply changes nothing.

    If it is THIS browser's own sign-in, the cookie is cleared as well and the person lands on the main page, exactly like "Log out".
    Otherwise they return to the settings with the list of sessions open again (`#sessions`, see js/open-dialog.js),
    because signing out several devices in a row is the usual use.
    Only the signed-in person's own rows can be reached: `delete_session` matches the id AND the user.
    """
    if steamid is None:
        return RedirectResponse("/", status_code=303)
    await run_db(crud.delete_session, db, steamid, session_id)
    if session_id == request.session.get(SESSION_ID_KEY):
        request.session.clear()
        return RedirectResponse("/", status_code=303)
    return RedirectResponse("/settings#sessions", status_code=303)


@router.post("/settings/hidden/unhide")
@limiter.limit(HIDDEN_LIMIT)
async def unhide_games(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):  # `request`: see app/ratelimit.py
    """Bring one hidden game back (`appid=<number>`) or all of them (`all=1`), then return to the settings with the pop-up open again (`#hidden`).

    A plain form POST, so it works without script.
    Anything that is not a number (or not this person's game) changes nothing.
    """
    if steamid is None:
        return RedirectResponse("/", status_code=303)
    fields = await form_values(request)
    if fields.get("all") == "1":
        await run_db(crud.unhide_all, db, steamid)
    elif fields.get("appid", "").isdigit():
        await run_db(crud.set_hidden, db, steamid, [int(fields["appid"])], False)
    return RedirectResponse("/settings#hidden", status_code=303)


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
