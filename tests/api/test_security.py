"""Browser-facing security (`app/security.py`) and the health check (`app/routers/health.py`).

Three groups: the response headers (and the templates/scripts that the Content-Security-Policy has to stay compatible with),
the cross-origin check on state-changing requests, and /healthz.
"""

import logging
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from app.db import crud
from app.db.session import Base, get_db
from app.main import app
from app.security import SECURITY_HEADERS, SecurityHeadersMiddleware, origin_of
from app.steam.client import Game as SteamGame

PROJECT_ROOT = Path(__file__).resolve().parents[2]
OWN_ORIGIN = "http://localhost:8000"  # APP_BASE_URL in the forced test environment (tests/conftest.py)
FOREIGN_ORIGIN = "https://evil.example"
BROWSER = {"accept": "text/html"}


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app, follow_redirects=False)
    app.dependency_overrides.clear()


# ---- response headers -----------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    ["/", "/no-such-page", "/healthz", "/static/css/app.css"],
    ids=["page", "themed-404", "healthz", "static-file"],
)
def test_every_response_carries_the_security_headers(client, path):
    response = client.get(path, headers=BROWSER)

    csp = response.headers["content-security-policy"]
    # The directives are spelled out here, not read from the module, so that weakening the policy has to change a test too.
    for directive in (
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "object-src 'none'",
        "frame-ancestors 'none'",
        "form-action 'self'",
    ):
        assert directive in csp
    assert "unsafe-inline" not in csp
    assert "unsafe-eval" not in csp
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "same-origin"
    assert response.headers["x-frame-options"] == "DENY"


def test_images_may_come_from_our_own_origin_and_exactly_valves_two_image_hosts():
    """The card loads covers and screenshots from Valve (privacy policy, section 5, names both hosts).
    No wildcard, no other host, and nothing else gains a host."""
    directives = {part.split(" ", 1)[0]: part.split(" ", 1)[1:] for part in SECURITY_HEADERS["Content-Security-Policy"].split("; ")}

    assert directives["img-src"] == ["'self' https://cdn.cloudflare.steamstatic.com https://shared.akamai.steamstatic.com"]
    for directive in ("default-src", "script-src", "style-src", "font-src", "connect-src"):
        assert directives[directive] == ["'self'"], f"{directive} must stay same-origin"


def test_the_cross_origin_refusal_also_carries_the_headers(client):
    response = client.post("/logout", headers={"origin": FOREIGN_ORIGIN})

    assert response.status_code == 403
    assert response.headers["x-content-type-options"] == "nosniff"


def test_a_header_the_route_set_itself_is_not_overwritten():
    def own_policy(request):
        return PlainTextResponse("hi", headers={"Content-Security-Policy": "default-src 'none'"})

    tiny = Starlette(routes=[Route("/", own_policy)])
    tiny.add_middleware(SecurityHeadersMiddleware)

    # `with` also runs the ASGI lifespan, which the middleware has to pass through untouched.
    with TestClient(tiny) as tiny_client:
        response = tiny_client.get("/")

    assert response.headers["content-security-policy"] == "default-src 'none'"
    assert response.headers["x-content-type-options"] == SECURITY_HEADERS["X-Content-Type-Options"]


def _template_sources() -> dict[str, str]:
    """Every template's text with Jinja comments removed (they may talk about `style=` without using it)."""
    sources = {}
    for path in sorted((PROJECT_ROOT / "app" / "templates").glob("*.html")):
        sources[path.name] = re.sub(r"\{#.*?#\}", "", path.read_text(encoding="utf-8"), flags=re.DOTALL)
    assert sources, "no templates found - the path in this test is wrong"
    return sources


@pytest.mark.parametrize(
    ("what", "pattern"),
    [
        ("an inline style attribute", r"\sstyle\s*="),
        ("a <style> element", r"<style\b"),
        ("an inline <script> (one without src)", r"<script\b(?![^>]*\bsrc\s*=)"),
        ("an on...= event-handler attribute", r"\son[a-z]+\s*="),
        ("a javascript: URL", r"javascript:"),
    ],
)
def test_templates_contain_nothing_the_content_security_policy_blocks(what, pattern):
    """The policy forbids inline scripts and styles, and a browser enforces that silently: the page just looks or behaves wrong.
    Keeping this test green is what keeps that class of breakage from reaching a browser. Put the style in a CSS class instead."""
    offenders = [name for name, source in _template_sources().items() if re.search(pattern, source, flags=re.IGNORECASE)]

    assert offenders == [], f"{what} in: {offenders}"


def test_scripts_do_not_use_what_the_content_security_policy_blocks():
    """`eval`, `new Function` and writing a style attribute or `cssText` are blocked without 'unsafe-eval' / 'unsafe-inline'.
    (`element.style.x = ...` and `style.setProperty()` are allowed, so they are not matched here.)"""
    blocked = re.compile(r"\beval\s*\(|new\s+Function\b|setAttribute\(\s*[\"']style|\.cssText\b")
    scripts = sorted((PROJECT_ROOT / "app" / "static" / "js").glob("*.js"))
    assert scripts, "no scripts found - the path in this test is wrong"

    offenders = [path.name for path in scripts if blocked.search(path.read_text(encoding="utf-8"))]

    assert offenders == []


# ---- the cross-origin check -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://localhost:8000", "http://localhost:8000"),
        ("https://example.com", "https://example.com"),
        ("https://example.com:443/", "https://example.com"),  # a browser leaves the default port out of Origin
        ("http://example.com:80", "http://example.com"),
        ("HTTPS://Example.COM/some/path/", "https://example.com"),  # only scheme, host and port count
        ("https://example.com:8443", "https://example.com:8443"),
        ("https://example.com:80", "https://example.com:80"),  # 80 is not the default for https
        ("http://[::1]:8000", "http://[::1]:8000"),
    ],
)
def test_origin_of(url, expected):
    assert origin_of(url) == expected


@pytest.mark.parametrize(
    "origin",
    [FOREIGN_ORIGIN, "null", "http://localhost:9999", "https://localhost:8000", "http://127.0.0.1:8000"],
    ids=["other-site", "null", "other-port", "other-scheme", "other-host-name"],
)
def test_a_post_from_another_origin_is_refused(client, origin):
    response = client.post("/logout", headers={"origin": origin})

    assert response.status_code == 403
    assert response.text == "Cross-origin request refused."
    assert "set-cookie" not in response.headers  # the logout did not run


def test_a_refused_post_changes_nothing(client, db, login_as):
    crud.get_or_create_user(db, "steam1")
    crud.upsert_owned_games(db, "steam1", [SteamGame(appid=10, name="Half-Life")])
    login_as(client, "steam1")

    response = client.post("/games/inclusion", json={"exclude": [10]}, headers={"origin": FOREIGN_ORIGIN})

    assert response.status_code == 403
    assert crud.count_included(db, "steam1") == 1  # the game is still in the pool


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
def test_every_state_changing_method_is_checked(client, method):
    """Refused before routing, so even a route that does not exist answers 403, not 404/405."""
    response = client.request(method, "/games/inclusion", headers={"origin": FOREIGN_ORIGIN})

    assert response.status_code == 403


def test_a_post_from_our_own_origin_goes_through(client, db, login_as):
    crud.get_or_create_user(db, "steam1")
    crud.upsert_owned_games(db, "steam1", [SteamGame(appid=10, name="Half-Life")])
    login_as(client, "steam1")

    response = client.post("/games/inclusion", json={"exclude": [10]}, headers={"origin": OWN_ORIGIN})

    assert response.status_code == 200
    assert response.json() == {"updated": 1, "pool_size": 0}


def test_a_post_without_an_origin_header_goes_through(client):
    """Non-browser clients (and these tests) send no Origin; browsers always do on a cross-origin POST.
    See OriginCheckMiddleware."""
    response = client.post("/logout")

    assert response.status_code == 303


def test_a_get_from_another_origin_is_not_affected(client):
    """Reading is not state-changing, and blocking it would also break legitimate cross-origin requests such as font loads."""
    response = client.get("/", headers={"origin": FOREIGN_ORIGIN})

    assert response.status_code == 200


# ---- /healthz -------------------------------------------------------------------------------------------------------------------------


class _BrokenSession:
    """Stands in for a database session whose server cannot be reached."""

    def execute(self, *args, **kwargs):
        raise OperationalError("SELECT 1", {}, Exception("connection to server at db.internal:5432 failed"))

    def close(self):  # a real Session has one, and `run_db` always calls it
        pass


def test_healthz_is_ok_when_the_database_answers(client):
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["cache-control"] == "no-store"
    assert "set-cookie" not in response.headers  # a probe must not mint sessions


def test_healthz_answers_head_requests(client):
    response = client.head("/healthz")

    assert response.status_code == 200
    assert response.content == b""


def test_healthz_is_a_503_when_the_database_is_down(client, caplog):
    app.dependency_overrides[get_db] = lambda: _BrokenSession()

    with caplog.at_level(logging.ERROR):
        response = client.get("/healthz")

    assert response.status_code == 503
    assert response.json() == {"status": "database_unavailable"}
    assert response.headers["cache-control"] == "no-store"
    assert "db.internal" not in response.text  # the error text can name hosts; it goes to the log only
    assert "db.internal" in caplog.text
    # One line per probe, never a traceback: Docker and monitors probe every few seconds, and a traceback each time buried the log during an outage.
    records = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(records) == 1 and records[0].exc_info is None
    assert "SELECT 1" not in caplog.text  # the statement is not part of the line either


def test_healthz_does_not_accept_post(client):
    assert client.post("/healthz").status_code == 405