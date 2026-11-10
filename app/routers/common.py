"""Things more than one router needs: the Jinja environment and the display-name refresh.

Kept out of main.py so routers can import them without importing the app itself (main imports the routers, so the reverse would be a circular import).
"""

from typing import Annotated

from fastapi import Depends, Request
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.config import settings
from app.db import crud
from app.db.session import get_db, run_db
from app.steam.client import get_persona_name

# Keys of the signed session cookie: who the login is for, which session_version it was issued under,
# and which sign-in row (UserSession) it belongs to (see current_steamid).
SESSION_STEAMID_KEY = "steamid"
SESSION_VERSION_KEY = "sv"
SESSION_ID_KEY = "sid"

# Path is relative to the working directory, so run the app from the project root (same rule as the /static mount in main.py).
templates = Jinja2Templates(directory="app/templates")
# Available in every template as {{ site_name }}; see Settings.site_name.
templates.env.globals["site_name"] = settings.site_name
# Also global: the footer (every page) and the legal pages read these; see Settings.contact_email and Settings.release_stage.
templates.env.globals["contact_email"] = settings.contact_email
templates.env.globals["release_stage"] = settings.release_stage


async def current_steamid(request: Request, db: Session = Depends(get_db)) -> str | None:
    """The logged-in user's SteamID, or None if the request has no valid login.
    The one place a login is decided.

    The cookie is signed, so it cannot be forged without SESSION_SECRET_KEY, but a signature alone cannot be *revoked*: a copied cookie stays valid until it expires.
    So the cookie also carries the user's `session_version` (key "sv") and is accepted only while it equals the value in the database.
    That one extra primary-key lookup per request is what makes "log out on all devices" work.
    The cookie also names its own sign-in (`UserSession`, key "sid") and is accepted only while that row exists and is this user's:
    deleting the row signs out that one device, from the settings list.
    The same query reads the row, so this costs no extra round trip.
    A cookie without a "sid" (issued before the devices list existed) is not accepted: its owner signs in once more.
    Together this means a user who no longer exists (deleted, or never created) is simply not logged in,
    instead of being silently re-created by the next endpoint that calls get_or_create_user.

    Every endpoint takes its SteamID from here, never straight from `request.session` (the rule in docs/ARCHITECTURE.md, section 2).
    A rejected cookie is cleared in the same response so the browser stops sending it.
    """
    steamid = request.session.get(SESSION_STEAMID_KEY)
    if steamid is None:
        return None

    cookie_version = request.session.get(SESSION_VERSION_KEY)
    session_id = request.session.get(SESSION_ID_KEY)
    state = await run_db(crud.get_session_state, db, steamid, session_id) if isinstance(steamid, str) and isinstance(session_id, str) else None
    # `type(...) is int` (not isinstance) so that a JSON `true` can never pass for version 1.
    if state is None or state.session_last_used is None or type(cookie_version) is not int or cookie_version != state.version:
        request.session.clear()
        return None
    # Used while signed in: remember the day, for the account (User.last_seen) and for this sign-in (UserSession.last_used).
    # Only a stale or missing value costs a write, so most requests add nothing.
    now = crud.utcnow()
    if state.last_seen is None or now - state.last_seen >= crud.LAST_SEEN_INTERVAL:
        await run_db(crud.touch_last_seen, db, steamid)
    if now - state.session_last_used >= crud.LAST_SEEN_INTERVAL:
        await run_db(crud.touch_session, db, session_id)
    return steamid


# Use as `steamid: CurrentSteamId` in a route signature.
CurrentSteamId = Annotated[str | None, Depends(current_steamid)]


async def refresh_persona_name(db: Session, steamid: str) -> None:
    """Fetch and store the user's current display name.
    Best-effort: if Steam doesn't answer, the old name (or none) stays."""
    name = await get_persona_name(steamid, settings.steam_api_key)
    if name:
        await run_db(crud.set_persona_name, db, steamid, name)
