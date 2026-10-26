"""Application wiring: builds the FastAPI app, installs middleware, mounts static files and includes the routers.

The routes themselves live in `app/routers/` (auth, pages, library, health); only app-wide behaviour (the themed 404, 429 and rejected-Steam-key pages) stays here.
Run from the project root (`uvicorn app.main:app`): /static and the templates use paths relative to the working directory.
"""

import logging

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from slowapi.errors import RateLimitExceeded
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from app.config import settings
from app.log_filters import RedactQueryString
from app.ratelimit import limiter
from app.routers import auth, health, library, pages
from app.routers.common import templates
from app.security import OriginCheckMiddleware, SecurityHeadersMiddleware, origin_of
from app.steam.client import SteamRequestError

logger = logging.getLogger(__name__)

# httpx logs every request URL at INFO level, and Steam's Web API carries our API key in the URL's query string,
# so any deployment that turns INFO logging on (a common default) would write the key to its logs on every sync.
# WARNING still reports real problems.
logging.getLogger("httpx").setLevel(logging.WARNING)

# The login callback's query string carries Steam's signed assertion, and uvicorn's access log would write it out in full on every login.
# If the server is ever run with something other than plain uvicorn (e.g. gunicorn), that server's access log needs the same treatment,
# and so does Nginx's (log `$uri` instead of `$request_uri`); see docs/ARCHITECTURE.md, section 2.
logging.getLogger("uvicorn.access").addFilter(RedactQueryString(auth.CALLBACK_PATH))

app = FastAPI()
# SlowAPI looks the limiter up here; the limits themselves are decorators on the routes (see app/ratelimit.py).
app.state.limiter = limiter
# The cookie is HttpOnly (page scripts cannot read it) and SameSite=Lax (not sent on cross-site POSTs) - both are Starlette's own flags.
# `max_age` is an inactivity limit, `https_only` follows APP_BASE_URL; see Settings for both.
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.session_secret_key,
    max_age=settings.session_max_age_seconds,
    same_site="lax",
    https_only=settings.session_https_only,
)
# Starlette runs the middleware added LAST first, so the order here is: security headers
# (outermost, so that even the origin check's 403 carries them) -> origin check -> session.
# See app/security.py for what each one does and does not protect against.
app.add_middleware(OriginCheckMiddleware, allowed_origin=origin_of(settings.app_base_url))
app.add_middleware(SecurityHeadersMiddleware)
# Fonts, CSS and JS.
# Path is relative to the working directory (like the templates), so run from the project root.
app.mount("/static", StaticFiles(directory="app/static"), name="static")

app.include_router(pages.router)
app.include_router(auth.router)
app.include_router(library.router)
app.include_router(health.router)


@app.exception_handler(StarletteHTTPException)
async def themed_404(request: Request, exc: StarletteHTTPException):
    """Show the themed 404 page when a person navigates to a missing page;
    everything else keeps FastAPI's default handling.

    Two things deliberately keep the default JSON response: requests that don't ask for HTML (fetch() calls, API clients),
    and missing files under /static (a broken font or script URL should not come back as an HTML page).
    """
    # The wording of the 404 page only depends on whether a session cookie exists;
    # it is not a permission check, so it reads the cookie directly instead of going through routers.common.current_steamid (which would cost a database query).
    is_page_miss = exc.status_code == 404 and not request.url.path.startswith("/static/")
    if is_page_miss and "text/html" in request.headers.get("accept", ""):
        return templates.TemplateResponse(request, "404.html", {"steamid": request.session.get("steamid")}, status_code=404)
    return await http_exception_handler(request, exc)


@app.exception_handler(RateLimitExceeded)
async def too_many_requests(request: Request, exc: RateLimitExceeded):
    """Answer a request that hit a rate limit with a 429: a themed page for people, JSON for everything else.

    Registered for this exact class because RateLimitExceeded is a subclass of Starlette's HTTPException,
    and Starlette picks the most specific handler, so `themed_404` above never sees it.
    `Retry-After` is the length of the limit's window, an upper bound on the wait (the counter may reset sooner).
    """
    assert exc.limit is not None  # always set by RateLimitExceeded.__init__; SlowAPI only declares it as `limit = None` on the class
    headers = {"Retry-After": str(exc.limit.limit.get_expiry())}
    if "text/html" in request.headers.get("accept", ""):
        return templates.TemplateResponse(request, "rate_limited.html", status_code=429, headers=headers)
    return JSONResponse({"detail": "Too many requests"}, status_code=429, headers=headers)


@app.exception_handler(SteamRequestError)
async def steam_rejected(request: Request, exc: SteamRequestError):
    """Answer a Steam call that Steam REFUSED (a wrong or revoked STEAM_API_KEY, typically) with a themed page for people and JSON for everything else.

    This is our configuration problem, not the visitor's and not a passing outage, so:
    - the status is 500 (a monitor must see it; the 503 "Steam isn't answering" page is for outages that fix themselves),
    - the page says it is on our side and that trying again will not help, and never mentions the key or any setting,
    - an ERROR line goes to the log, because nobody else will tell the owner the key stopped working.
    `str(exc)` is safe to log: SteamRequestError carries only the HTTP status, never the request URL (which holds the key).
    The sync cooldown has already been given back by the route (`refresh_games`), so the person is not locked out of retrying once it is fixed.
    """
    logger.error("%s", exc)
    if "text/html" in request.headers.get("accept", ""):
        return templates.TemplateResponse(request, "steam_misconfigured.html", status_code=500)
    return JSONResponse({"detail": "Steam is not available to this server right now"}, status_code=500)