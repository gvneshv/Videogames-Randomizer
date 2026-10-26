"""The themed error pages: 500 (anything unplanned), 405 (a button's address typed into the bar) and 403 (the cross-origin refusal).

The 404, 429 and rejected-Steam-key pages have their own tests (test_ratelimit.py, test_sync_api.py);
this file also checks that adding a catch-all 500 handler did not displace them.
"""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.security import SECURITY_HEADERS

BROWSER = {"accept": "text/html"}
FOREIGN_ORIGIN = "https://evil.example"
SECRET = "SECRET-INTERNAL-DETAIL"


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def crashing_client():
    """A client for a route that raises an unplanned error.

    `raise_server_exceptions=False` because Starlette re-raises after sending its 500 (so the server can log it),
    and the TestClient would otherwise re-raise that into the test instead of returning the response.
    """

    async def boom():
        raise RuntimeError(SECRET)

    app.add_api_route("/__boom", boom, methods=["GET", "POST"])
    try:
        yield TestClient(app, raise_server_exceptions=False)
    finally:
        app.router.routes.pop()


# --- 500 ---


def test_an_unplanned_error_is_a_themed_500_page(crashing_client):
    response = crashing_client.get("/__boom", headers=BROWSER)

    assert response.status_code == 500
    assert "text/html" in response.headers["content-type"]
    assert "Something went wrong on our side" in response.text
    assert 'href="/"' in response.text  # a way out


def test_the_500_page_says_nothing_about_the_error(crashing_client):
    response = crashing_client.get("/__boom", headers=BROWSER)

    for leak in (SECRET, "RuntimeError", "Traceback"):
        assert leak not in response.text


def test_the_500_response_carries_the_security_headers_itself(crashing_client):
    """Starlette builds this response outside the middleware stack, so SecurityHeadersMiddleware never sees it."""
    response = crashing_client.get("/__boom", headers=BROWSER)

    for name, value in SECURITY_HEADERS.items():
        assert response.headers[name] == value
    assert response.headers["cache-control"] == "no-store"


def test_a_non_browser_gets_a_json_500_without_details(crashing_client):
    response = crashing_client.post("/__boom", json={})

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    assert SECRET not in response.text
    assert response.headers["x-content-type-options"] == "nosniff"


def test_the_500_page_works_for_a_logged_in_visitor_too(crashing_client, login_as):
    """The page must not depend on the session: the failure may be exactly the session or the database."""
    login_as(crashing_client, "steam1")  # no such user in the database

    response = crashing_client.get("/__boom", headers=BROWSER)

    assert response.status_code == 500
    assert "Something went wrong on our side" in response.text


def test_the_rejected_key_page_is_still_its_own_page():
    """SteamRequestError has a handler of its own; the catch-all must not take it over."""
    from app.steam.client import SteamRequestError

    async def rejected():
        raise SteamRequestError(403)

    app.add_api_route("/__rejected", rejected)
    try:
        response = TestClient(app, raise_server_exceptions=False).get("/__rejected", headers=BROWSER)
    finally:
        app.router.routes.pop()

    assert response.status_code == 500
    assert "Steam refused our request" in response.text
    assert "Something went wrong on our side" not in response.text


# --- 405 ---


@pytest.mark.parametrize("path", ["/logout", "/logout/all", "/randomize", "/games/refresh"])
def test_opening_a_buttons_address_shows_the_themed_405(client, path):
    response = client.get(path, headers=BROWSER)

    assert response.status_code == 405
    assert "can't be opened directly" in response.text
    assert "POST" in response.headers["allow"]  # the header that makes a 405 a 405 survives the themed page


def test_a_405_for_a_non_browser_stays_json(client):
    response = client.get("/logout")

    assert response.status_code == 405
    assert response.json() == {"detail": "Method Not Allowed"}


# --- 403 (origin check) ---


def test_a_cross_origin_post_from_a_browser_gets_the_themed_403(client):
    response = client.post("/logout", headers={**BROWSER, "origin": FOREIGN_ORIGIN})

    assert response.status_code == 403
    assert "Request refused" in response.text
    assert "text/html" in response.headers["content-type"]
    assert response.headers["content-security-policy"] == SECURITY_HEADERS["Content-Security-Policy"]
    assert "set-cookie" not in response.headers  # the logout did not run, and no session was started


def test_a_cross_origin_post_from_a_script_keeps_the_plain_refusal(client):
    response = client.post("/logout", headers={"origin": FOREIGN_ORIGIN})

    assert response.status_code == 403
    assert response.text == "Cross-origin request refused."


# --- what keeps its old behaviour ---


def test_a_missing_page_is_still_the_themed_404(client):
    response = client.get("/no-such-page", headers=BROWSER)

    assert response.status_code == 404
    assert "Page not found" in response.text


def test_a_missing_static_file_is_still_a_json_404(client):
    response = client.get("/static/nope.css", headers=BROWSER)

    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


def test_an_unauthorised_apply_stays_json_for_the_script(client):
    """library.js reads the 401 and shows its own dialog; a themed page here would break it."""
    response = client.post("/games/inclusion", json={"exclude": []}, headers=BROWSER)

    assert response.status_code == 401
    assert response.json() == {"detail": "Not logged in"}