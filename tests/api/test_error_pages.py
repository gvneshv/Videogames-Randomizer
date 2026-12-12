"""The themed error pages: 500 (anything unplanned), 503 (the database does not answer), 405 (a button's address typed into the bar) and 403 (the cross-origin refusal).

The 404, 429 and rejected-Steam-key pages have their own tests (test_ratelimit.py, test_sync_api.py);
this file also checks that adding a catch-all 500 handler did not displace them.
"""

import logging

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError, InterfaceError, OperationalError, ProgrammingError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.db.session import get_db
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


@pytest.mark.parametrize("path", ["/logout", "/logout/others", "/randomize", "/games/refresh"])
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


# --- 503: the database does not answer ---

HOST_DETAIL = 'connection to server at "db.internal", port 6432 failed: Connection refused'
SQL_DETAIL = "SELECT secret_column FROM users WHERE steamid = %(steamid)s"
PARAMETER_DETAIL = "76561198000000001"


def _driver_error() -> OperationalError:
    """What SQLAlchemy raises when PostgreSQL or PgBouncer cannot be reached: the statement and its parameters, wrapping the driver's own message."""
    return OperationalError(SQL_DETAIL, {"steamid": PARAMETER_DETAIL}, Exception(f"connection failed: {HOST_DETAIL}\nsecond line of the driver message"))


class _DeadSession:
    """A database session whose server cannot be reached: every call raises."""

    def __getattr__(self, name):
        def fail(*args, **kwargs):
            raise _driver_error()

        return fail


@pytest.fixture
def database_down(client, login_as):
    """A signed-in client whose every database call fails the way a stopped PostgreSQL does.
    Signed in, because an anonymous visit to the main page never touches the database."""
    app.dependency_overrides[get_db] = lambda: _DeadSession()
    login_as(client, "76561198000000001")
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def raising_route():
    """Add a route that raises whatever the test puts in `.exception`, and remove it afterwards."""

    class Holder:
        exception: Exception = RuntimeError("unset")

    async def boom():
        raise Holder.exception

    app.add_api_route("/__db", boom, methods=["GET"])
    try:
        yield Holder
    finally:
        app.router.routes.pop()


def test_a_dead_database_gives_a_themed_503_page(database_down):
    response = database_down.get("/", headers=BROWSER)

    assert response.status_code == 503
    assert "text/html" in response.headers["content-type"]
    assert "The site is catching its breath" in response.text
    assert 'href="/"' in response.text  # a way out
    assert response.headers["retry-after"] == "30"
    assert response.headers["cache-control"] == "no-store"


def test_the_503_page_says_nothing_about_the_cause(database_down):
    response = database_down.get("/", headers=BROWSER)

    for leak in ("db.internal", "OperationalError", "Traceback", SQL_DETAIL, PARAMETER_DETAIL, "psycopg"):
        assert leak not in response.text


def test_the_503_response_carries_the_security_headers(database_down):
    response = database_down.get("/", headers=BROWSER)

    for name, value in SECURITY_HEADERS.items():
        assert response.headers[name.lower()] == value


def test_a_script_gets_a_json_503_it_can_retry_on(database_down):
    """The library's Apply button is a fetch() call: it must see a status it can act on, not an HTML page, and the ticks stay pending (library.js)."""
    response = database_down.post("/games/inclusion", json={"include": [1]}, headers={"origin": "http://localhost:8000"})

    assert response.status_code == 503
    assert response.json() == {"detail": "The service is temporarily unavailable"}
    assert response.headers["retry-after"] == "30"


@pytest.mark.parametrize(
    "exception",
    [
        _driver_error(),
        InterfaceError("SELECT 1", {}, Exception("the connection is closed")),
        PoolTimeoutError("QueuePool limit of size 10 overflow 10 reached, connection timed out, timeout 10.00"),
    ],
    ids=["cannot-connect", "connection-unusable", "pool-timeout"],
)
def test_every_kind_of_unavailable_database_is_a_503(raising_route, exception):
    raising_route.exception = exception

    response = TestClient(app, raise_server_exceptions=False).get("/__db", headers=BROWSER)

    assert response.status_code == 503


@pytest.mark.parametrize(
    "exception",
    [
        IntegrityError("INSERT ...", {}, Exception("duplicate key")),
        ProgrammingError("SELECT nope FROM nowhere", {}, Exception('relation "nowhere" does not exist')),
        RuntimeError("anything else"),
    ],
    ids=["integrity", "programming", "unplanned"],
)
def test_our_own_database_bugs_are_still_the_500_path(raising_route, exception, caplog):
    """A wrong query is OUR bug, not an outage: it must not be dressed up as "try again in a minute".
    It keeps the 500 page, and so reaches uvicorn, which logs the traceback that the fix needs (the test client does not run uvicorn, so only the response shows it)."""
    raising_route.exception = exception

    with caplog.at_level(logging.ERROR):
        response = TestClient(app, raise_server_exceptions=False).get("/__db", headers=BROWSER)

    assert response.status_code == 500
    assert "Something went wrong on our side" in response.text
    assert "Database unavailable" not in caplog.text  # the outage handler never saw it


def test_an_outage_logs_one_short_line_and_no_traceback(database_down, caplog):
    with caplog.at_level(logging.DEBUG):
        database_down.get("/", headers=BROWSER)

    records = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(records) == 1
    assert records[0].exc_info is None  # the point of the handler: no traceback
    assert "Traceback" not in caplog.text
    message = records[0].getMessage()
    # The exact shape, so that SQLAlchemy's own wrapper text ("(psycopg.OperationalError) ...", then the SQL) can never replace the driver's message.
    assert f"OperationalError: connection failed: {HOST_DETAIL}" in message  # what the operator needs
    assert "GET /" in message
    assert "second line" not in message  # one line of the driver message only
    assert SQL_DETAIL not in caplog.text and PARAMETER_DETAIL not in caplog.text  # statements and parameters are people's data


def test_the_logged_request_path_has_no_query_string(raising_route, caplog):
    raising_route.exception = _driver_error()

    with caplog.at_level(logging.ERROR):
        TestClient(app, raise_server_exceptions=False).get("/__db?openid.sig=SECRET-ASSERTION", headers=BROWSER)

    assert "/__db" in caplog.text
    assert "SECRET-ASSERTION" not in caplog.text
