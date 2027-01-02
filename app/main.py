"""Application wiring: builds the FastAPI app, installs middleware, mounts static files and includes the routers.

The routes themselves live in `app/routers/` (auth, pages, library, health); only app-wide behaviour stays here:
logging, the middleware stack, and the themed error pages (404, 405, 403, 429, 500, the database-unavailable 503, and the rejected-Steam-key 500).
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
from app.db.errors import DATABASE_UNAVAILABLE, describe
from app.log.filters import RedactQueryString
from app.log.setup import configure_logging
from app.ratelimit import limiter
from app.routers import account_settings, achievements, auth, content_flags, folders, game_details, health, language, legal, library, pages, wallpaper, wishlist
from app.routers.common import templates
from app.security import SECURITY_HEADERS, OriginCheckMiddleware, SecurityHeadersMiddleware, origin_of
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

# After the filters above on purpose (order does not change what they do, but it keeps "what is redacted" and "where it goes" in reading order).
# Filters belong to the loggers, so the log file receives the same redacted lines as the terminal.
configure_logging(settings.log_file, settings.log_level)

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
app.include_router(language.router)
app.include_router(auth.router)
app.include_router(library.router)
app.include_router(folders.router)
app.include_router(health.router)
app.include_router(legal.router)
app.include_router(account_settings.router)
app.include_router(wallpaper.router)
app.include_router(wishlist.router)
app.include_router(game_details.router)
app.include_router(content_flags.router)
app.include_router(achievements.router)


# The statuses that get a themed page when a person navigates to them; anything else keeps FastAPI's default JSON.
# 401 and 422 are not here: they come from fetch() calls (Apply), which show their own dialog and never navigate to the response.
# 403 is not here either: the only 403 is the origin check's, which answers from middleware before routing (see OriginCheckMiddleware.refusal).
THEMED_HTTP_ERRORS = {404: "404.html", 405: "405.html"}


@app.exception_handler(StarletteHTTPException)
async def themed_http_error(request: Request, exc: StarletteHTTPException):
    """Show a themed page for the HTTP errors a person can reach by navigating (see THEMED_HTTP_ERRORS);
    everything else keeps FastAPI's default handling.

    Two things deliberately keep the default JSON response: requests that don't ask for HTML (fetch() calls, API clients),
    and anything under /static (a broken font or script URL should not come back as an HTML page).
    """
    template = THEMED_HTTP_ERRORS.get(exc.status_code)
    if template and not request.url.path.startswith("/static/") and "text/html" in request.headers.get("accept", ""):
        # The wording of the 404 page only depends on whether a session cookie exists;
        # it is not a permission check, so it reads the cookie directly instead of going through routers.common.current_steamid (which would cost a database query).
        context = {"steamid": request.session.get("steamid")}
        return templates.TemplateResponse(request, template, context, status_code=exc.status_code, headers=exc.headers)
    return await http_exception_handler(request, exc)


@app.exception_handler(RateLimitExceeded)
async def too_many_requests(request: Request, exc: RateLimitExceeded):
    """Answer a request that hit a rate limit with a 429: a themed page for people, JSON for everything else.

    Registered for this exact class because RateLimitExceeded is a subclass of Starlette's HTTPException,
    and Starlette picks the most specific handler, so `themed_http_error` above never sees it.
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


# Seconds a browser or script is told to wait; a recovered database is usually back well within that.
DATABASE_RETRY_AFTER = "30"


async def database_unavailable(request: Request, exc: Exception):
    """Answer a request that failed because the database did not answer with a 503: a themed page for people, JSON for everything else.

    One ERROR line goes to the log (the class, the driver's first message line, and the request's method and PATH, never its query string);
    the traceback does not, because it is the same hundreds of lines for every request while the database is down and says nothing the first line does not
    (app/db/errors.py).
    The response says nothing about the cause: the driver's message can name hosts.

    Registered for the exact classes in DATABASE_UNAVAILABLE and not for Exception: this runs inside the middleware stack,
    so unlike `server_error` below the security headers are added by the middleware as usual.
    Every other database error (our own bugs) still reaches `server_error` with its traceback.
    """
    logger.error("Database unavailable on %s %s: %s", request.method, request.url.path, describe(exc))
    headers = {"Retry-After": DATABASE_RETRY_AFTER, "Cache-Control": "no-store"}
    if "text/html" in request.headers.get("accept", ""):
        return templates.TemplateResponse(request, "database_unavailable.html", status_code=503, headers=headers)
    return JSONResponse({"detail": "The service is temporarily unavailable"}, status_code=503, headers=headers)


for _database_error in DATABASE_UNAVAILABLE:
    app.add_exception_handler(_database_error, database_unavailable)


@app.exception_handler(Exception)
async def server_error(request: Request, exc: Exception):
    """The last resort: any error nobody planned for becomes a themed 500 page (people) or a bare JSON 500 (everything else), with nothing about the error in it.

    Starlette runs this handler in `ServerErrorMiddleware`, which sits OUTSIDE every middleware added above.
    That has three consequences, all handled here instead of discovered in production:
    - `SecurityHeadersMiddleware` never sees this response, so the headers are added by hand (the CSP matters: the page loads our own CSS and scripts).
    - The session is not available, so `500.html` must not use it (it does not; the 404 page does, this one is deliberately plainer).
    - After sending the response, Starlette RE-RAISES `exc`, and uvicorn logs it with the full traceback (logger `uvicorn.error`, which goes to the log file too).
      So this handler does not log: doing so would write every traceback twice.
    `Cache-Control: no-store` keeps a proxy or browser from remembering a transient failure as the page's content.
    """
    headers = {**SECURITY_HEADERS, "Cache-Control": "no-store"}
    if "text/html" in request.headers.get("accept", ""):
        return templates.TemplateResponse(request, "500.html", status_code=500, headers=headers)
    return JSONResponse({"detail": "Internal server error"}, status_code=500, headers=headers)
