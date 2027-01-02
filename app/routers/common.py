"""Things more than one router needs: the Jinja environment and the display-name refresh.

Kept out of main.py so routers can import them without importing the app itself (main imports the routers, so the reverse would be a circular import).
"""

import datetime
from functools import partial
from typing import Annotated
from urllib.parse import parse_qs

from fastapi import Depends, Request
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.config import settings
from app.db import crud
from app.db.session import get_db, run_db
from app.i18n.translate import LANGUAGE_COOKIE, pick_language, translate
from app.steam.client import get_persona_name
from app.steam.pricing import effective_price

# Keys of the signed session cookie: who the login is for, and which sign-in row (UserSession) it belongs to (see current_steamid).
# Cookies issued before the per-user counter was dropped also carry an "sv" key; it is simply ignored.
SESSION_STEAMID_KEY = "steamid"
SESSION_ID_KEY = "sid"
#: Set in the (signed) cookie when the person ticked the terms box and pressed "Sign in through Steam"; read by the callback after the round trip to Steam.
SESSION_TERMS_KEY = "terms_accepted"

def language_context(request: Request) -> dict:
    """`lang` and `t("key", ...)` for every template rendered with a request (see app/i18n/translate.py)."""
    language = pick_language(request.cookies.get(LANGUAGE_COOKIE), request.headers.get("accept-language"))
    return {"lang": language, "t": partial(translate, language)}


# Path is relative to the working directory, so run the app from the project root (same rule as the /static mount in main.py).
templates = Jinja2Templates(directory="app/templates", context_processors=[language_context])
# Available in every template as {{ site_name }}; see Settings.site_name.
templates.env.globals["site_name"] = settings.site_name
# Also global: the footer (every page) and the legal pages read these; see Settings.contact_email and Settings.release_stage.
templates.env.globals["contact_email"] = settings.contact_email
templates.env.globals["release_stage"] = settings.release_stage


def format_usd(cents: int | None) -> str | None:
    """A stored price (US cents, see models.Game.price_usd_cents) as text such as "$9.99"; None when there is no price.

    The ONE place the wishlist's prices are turned into text: the page renders its rows with it and the JSON endpoints send the same string,
    so the server-rendered list and the one the script rebuilds after a fetch can never disagree.
    No rounding is involved: cents are whole numbers.
    """
    if cents is None or cents < 0:
        return None
    return f"${cents // 100:,}.{cents % 100:02d}"


def price_parts(
    final_cents: int | None,
    original_cents: int | None,
    discount_pct: int | None,
    ends_at: datetime.datetime | None,
) -> dict[str, str | int | None]:
    """The wishlist's price as the page shows it: {"price": "$7.49", "sale": "-50%", "sale_title": "Regular price $14.99, sale ends 14 Dec 2026",
    "sale_original": "$14.99", "sale_ends": "14 Dec 2026", "cents": 749, "off": 50}.

    `cents` and `off` are the same facts as numbers, for the page's sort buttons; everything about the sale is None unless a sale is still running NOW
    (steam/pricing.effective_price decides, so a sale that ended since the last fetch shows the regular price and no badge).
    Text comes from format_usd, so every place that shows a price says it the same way.
    """
    effective = effective_price(final_cents, original_cents, discount_pct, ends_at, crud.utcnow())
    sale = effective.discount_pct is not None and effective.original_cents is not None
    original = format_usd(effective.original_cents) if sale else None
    # Day, month name, year: a date that reads the same in every country.
    # The end is stored in UTC, so near midnight it can differ by a day from the visitor's own.
    ends = f"{ends_at.day} {ends_at:%b %Y}" if sale and ends_at is not None else None
    title = f"Regular price {original}" + (f", sale ends {ends}" if ends else "") if sale else None
    return {
        "price": format_usd(effective.cents),
        "sale": f"-{effective.discount_pct}%" if sale else None,
        "sale_title": title,
        "sale_original": original,
        "sale_ends": ends,
        "cents": effective.cents,
        "off": effective.discount_pct if sale else None,
    }


async def current_steamid(request: Request, db: Session = Depends(get_db)) -> str | None:
    """The logged-in user's SteamID, or None if the request has no valid login.
    The one place a login is decided.

    The cookie is signed, so it cannot be forged without SESSION_SECRET_KEY, but a signature alone cannot be *revoked*: a copied cookie stays valid until it expires.
    So the cookie names its own sign-in (`UserSession`, key "sid") and is accepted only while that row exists and is this user's.
    Deleting the row signs out that one device (the settings list, or "Log out"); deleting all of the user's other rows is "Log out other devices".
    The row is read in the same query as the user (one join per request), so this costs no extra round trip.
    A cookie without a "sid" (issued before the devices list existed) is not accepted: its owner signs in once more.
    Together this means a user who no longer exists (deleted, or never created) is simply not logged in,
    instead of being silently re-created by the next endpoint that calls get_or_create_user.

    Every endpoint takes its SteamID from here, never straight from `request.session` (the rule in docs/ARCHITECTURE.md, section 2).
    A rejected cookie is cleared in the same response so the browser stops sending it.
    """
    steamid = request.session.get(SESSION_STEAMID_KEY)
    if steamid is None:
        return None

    session_id = request.session.get(SESSION_ID_KEY)
    # Anything but two strings (a number, a list, a missing key) cannot name a row: it is not looked up at all.
    state = await run_db(crud.get_session_state, db, steamid, session_id) if isinstance(steamid, str) and isinstance(session_id, str) else None
    if state is None or state.session_last_used is None:
        request.session.clear()
        return None
    # Used while signed in: remember the day, for the account (User.last_seen) and for this sign-in (UserSession.last_used).
    # Only a stale or missing value costs a write, so most requests add nothing.
    now = crud.utcnow()
    if state.last_seen is None or now - state.last_seen >= crud.LAST_SEEN_INTERVAL:
        await run_db(crud.touch_last_seen, db, steamid)
    if now - state.session_last_used >= crud.LAST_SEEN_INTERVAL:
        await run_db(crud.touch_session, db, session_id)
    # For routers/wallpaper.py, which answers `/wallpaper.css` on every page and must not cost a second query to do it.
    request.state.use_wallpaper = state.use_wallpaper
    return steamid


# Use as `steamid: CurrentSteamId` in a route signature.
CurrentSteamId = Annotated[str | None, Depends(current_steamid)]


async def refresh_persona_name(db: Session, steamid: str) -> None:
    """Fetch and store the user's current display name.
    Best-effort: if Steam doesn't answer, the old name (or none) stays."""
    name = await get_persona_name(steamid, settings.steam_api_key)
    if name:
        await run_db(crud.set_persona_name, db, steamid, name)


#: The forms on this site have a few short fields; anything longer is not our form.
#  (FastAPI's `Form` would need the python-multipart package, see routers/account_settings.py.)
MAX_FORM_BYTES = 1024


async def form_values(request: Request) -> dict[str, str]:
    """The fields of a plain urlencoded form, the first value of each; empty if the body is not one."""
    body = (await request.body())[:MAX_FORM_BYTES].decode("utf-8", errors="replace")
    return {name: values[0] for name, values in parse_qs(body).items()}