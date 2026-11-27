"""Browser-facing security: response headers and the cross-origin check for state-changing requests.

Both are small pure-ASGI middlewares, wired in `app/main.py`.
Pure ASGI (instead of Starlette's BaseHTTPMiddleware) because they only touch headers and never need to read or wrap a response body.

What each one is for, and what it is deliberately NOT:

- `SecurityHeadersMiddleware` adds a strict Content-Security-Policy and a few companion headers to every response the app produces.
  It does not set HSTS: that header is only meaningful over HTTPS, and TLS ends at Nginx, so Nginx owns it (docs/ARCHITECTURE.md, section 10).
  It also does not cover `/static` once Nginx serves those files directly, so Nginx has to add `X-Content-Type-Options` for them itself.
- `OriginCheckMiddleware` refuses a POST/PUT/PATCH/DELETE whose `Origin` header names another site.
  That is a second layer on top of the SameSite=Lax session cookie, which already stops browsers from attaching the cookie to cross-site POSTs.
  It is not a login check and it does not stop non-browser clients (they can send any header); it only stops *other websites* from driving a visitor's browser.
"""

from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.routers.common import templates

# The policy is deliberately strict because the pages need so little:
# our own CSS, JS, fonts and images, same-origin fetch() for the library checklist, and no inline scripts or styles anywhere.
# `tests/api/test_security.py` scans the templates for inline `style=`, `<style>`, `<script>` bodies and `on*=` handlers,
# so a template change that would be blocked in the browser fails the test run instead of silently breaking a page.
#
# Game covers and screenshots load straight from Valve's two image hosts (the card, static/js/game-card.js), so exactly those two are in `img-src`.
# One thing the metadata slice will still have to revisit (it is NOT allowed today, on purpose):
# - Per-user wallpapers must not use an inline `style=` attribute (see the note in app.css); they arrive as the served stylesheet
#   `/wallpaper.css`. A class, a served stylesheet, or `element.style.setProperty()` from a script all pass this policy, a `style=` attribute does not.
#
# `form-action 'self'` is safe for the Steam login because that is a plain link (a GET navigation), not a form submission.
CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' https://cdn.cloudflare.steamstatic.com https://shared.akamai.steamstatic.com",
        "font-src 'self'",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
)

SECURITY_HEADERS = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
    # `same-origin`: nothing is sent to other sites, not even the origin.
    # Page URLs carry `?notice=...`, and Valve and GitHub have no use for them.
    "Referrer-Policy": "same-origin",
    # Redundant with `frame-ancestors 'none'` above; kept for old browsers that only know this header.
    "X-Frame-Options": "DENY",
}

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

_DEFAULT_PORTS = {"http": 80, "https": 443}


def origin_of(url: str) -> str:
    """The `Origin` a browser sends for pages served from `url`: lower-case `scheme://host[:port]`, no path, no default port.

    Browsers leave the port out when it is the default for the scheme, so the comparison in `OriginCheckMiddleware` has to as well.
    Takes the configured public URL (APP_BASE_URL) rather than the request's Host header,
    because behind a reverse proxy the Host the app sees may not be what the browser used.
    """
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    host = parts.hostname or ""
    if ":" in host:  # an IPv6 literal; urlsplit strips the brackets that the Origin header keeps
        host = f"[{host}]"
    if parts.port in (None, _DEFAULT_PORTS.get(scheme)):
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{parts.port}"


class SecurityHeadersMiddleware:
    """Add `SECURITY_HEADERS` to every HTTP response, unless the route already set that header itself."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    if name not in headers:
                        headers[name] = value
            await send(message)

        await self.app(scope, receive, send_with_headers)


class OriginCheckMiddleware:
    """Answer 403 to a state-changing request that a different website's page sent.

    Rule: if the request carries an `Origin` header, it must equal our own origin.
    That includes the literal `Origin: null` (sent from sandboxed frames and some redirect chains), which is not ours either.
    A request with no `Origin` header at all passes: browsers attach it to every cross-origin POST,
    so its absence means a non-browser client (curl, our tests) or a very old browser, and for those the SameSite=Lax cookie remains the protection.

    Local-development gotcha: the allowed origin comes from APP_BASE_URL, so the site must be opened at exactly that address.
    `http://127.0.0.1:8000` against `APP_BASE_URL=http://localhost:8000` is a different origin and every POST gets this 403.
    """

    def __init__(self, app: ASGIApp, allowed_origin: str) -> None:
        self.app = app
        self.allowed_origin = allowed_origin

    @staticmethod
    def refusal(scope: Scope) -> Response:
        """The 403 itself: a themed page for a browser navigation (a form posted from the wrong address), plain text for anything else.

        This runs before the session and the routes, so the page is rendered from the scope alone (`403.html` needs nothing else).
        The security headers are added on the way out by `SecurityHeadersMiddleware`, which wraps this middleware.
        """
        if "text/html" in Headers(scope=scope).get("accept", ""):
            return templates.TemplateResponse(Request(scope), "403.html", status_code=403)
        return PlainTextResponse("Cross-origin request refused.", status_code=403)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] in UNSAFE_METHODS:
            origin = Headers(scope=scope).get("origin")
            if origin is not None and origin != self.allowed_origin:
                refusal = self.refusal(scope)
                await refusal(scope, receive, send)
                return
        await self.app(scope, receive, send)