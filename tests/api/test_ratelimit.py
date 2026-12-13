"""Rate limits (`app/ratelimit.py`) and the 429 answer (`too_many_requests` in `app/main.py`).

The budgets below are spelled out as numbers on purpose, not imported from the module:
a limit that is quietly loosened (or removed) should have to change a test as well.
Counters are emptied before every test by an autouse fixture in conftest.py.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import crud
from app.db.session import Base, get_db
from app.main import app
from app.ratelimit import limiter
from app.routers.auth import CALLBACK_PATH

BROWSER = {"accept": "text/html"}
OTHER_ADDRESS = ("203.0.113.7", 50000)  # from the documentation range, so it can never be a real client


@pytest.fixture
def client():
    return TestClient(app, follow_redirects=False)


@pytest.fixture(autouse=True)
def no_steam_calls(monkeypatch):
    """The callback asks Steam to confirm a login, which must never happen in a test.
    Answering `None` ("not a valid login") is what it would say for the empty query string these tests send."""

    async def not_a_login(query_params, expected_return_to):
        return None

    monkeypatch.setattr("app.routers.auth.verify_login_callback", not_a_login)


def press(client: TestClient, method: str, path: str, times: int, **kwargs) -> list[int]:
    return [client.request(method, path, **kwargs).status_code for _ in range(times)]


def exhaust_randomize(client: TestClient) -> None:
    assert 429 not in press(client, "POST", "/randomize", 30)


# ---- the budgets ----------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "budget", "kwargs"),
    [
        ("POST", "/auth/steam/login", 10, {"data": {"accept": "1"}}),
        ("GET", CALLBACK_PATH, 10, {}),
        ("POST", "/games/refresh", 5, {}),
        ("POST", "/randomize", 30, {}),
        ("POST", "/games/inclusion", 30, {"json": {"include": []}}),
        ("POST", "/games/completed", 30, {"json": {"complete": []}}),
        ("POST", "/games/hidden", 30, {"json": {"hide": []}}),
        ("POST", "/settings/hidden/unhide", 30, {"data": {"all": "1"}}),
        ("POST", "/settings/delete", 5, {}),  # the one budget that is per HOUR, not per minute; an anonymous press counts like any other
        ("POST", "/settings/wallpaper", 6, {}),  # per hour too: a build downloads ~150 covers
        ("POST", "/wishlist/bought", 5, {"json": {"appid": 1}}),
        ("POST", "/wishlist/ticks", 30, {"json": {"tick": []}}),
        ("POST", "/wishlist/pick", 30, {}),
        ("POST", "/wishlist/prices", 5, {}),
        ("GET", "/games/1/details", 60, {}),
    ],
    ids=["login", "login-callback", "refresh", "randomize", "apply-ticks", "complete-games", "hide-games", "unhide-games", "delete-account", "create-wallpaper",
         "wishlist-bought", "tick-wishlist", "pick-wishlist", "wishlist-prices", "game-details"],
)
def test_a_route_allows_exactly_its_budget_per_minute_and_then_answers_429(client, method, path, budget, kwargs):
    statuses = press(client, method, path, budget + 1, **kwargs)

    assert 429 not in statuses[:budget]
    assert statuses[budget] == 429


def test_the_limiter_is_switched_on():
    """SlowAPI reads RATELIMIT_ENABLED from the environment itself; tests/conftest.py pins it to true.
    If this fails, something turned the limiter off and every test above would pass for the wrong reason."""
    assert limiter.enabled is True


def test_every_address_has_its_own_budget(client):
    exhaust_randomize(client)
    assert client.post("/randomize").status_code == 429

    someone_else = TestClient(app, follow_redirects=False, client=OTHER_ADDRESS)

    assert someone_else.post("/randomize").status_code != 429


def test_a_limit_on_one_route_does_not_touch_the_others(client):
    exhaust_randomize(client)
    assert client.post("/randomize").status_code == 429

    assert client.get("/").status_code == 200
    assert client.post("/logout").status_code == 303
    assert client.post("/games/refresh").status_code != 429


def test_a_request_over_the_limit_is_not_carried_out(client, monkeypatch, login_as):
    """The limit has to sit IN FRONT of the work, not after it: the sixth press of "Fetch my games" must not even reach the database claim."""
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    crud.get_or_create_user(db, "steam1")
    app.dependency_overrides[get_db] = lambda: db
    claims = []
    real_claim_sync = crud.claim_sync

    def counting_claim_sync(*args, **kwargs):
        claims.append(1)
        return real_claim_sync(*args, **kwargs)

    monkeypatch.setattr(crud, "claim_sync", counting_claim_sync)
    monkeypatch.setattr("app.routers.library.get_owned_games", _no_games)
    monkeypatch.setattr("app.routers.library.get_wishlist", _no_games)  # the wishlist rides along; an empty one is all this test needs
    login_as(client, "steam1")
    try:
        statuses = press(client, "POST", "/games/refresh", 6)
    finally:
        app.dependency_overrides.clear()
        db.close()

    assert statuses[5] == 429
    assert len(claims) == 5


async def _no_games(steamid, api_key):
    return []


# ---- the 429 answer -------------------------------------------------------------------------------------------------------------------


def test_a_browser_gets_the_themed_429_page(client):
    exhaust_randomize(client)

    response = client.post("/randomize", headers=BROWSER)

    assert response.status_code == 429
    assert "text/html" in response.headers["content-type"]
    assert "Slow down a little" in response.text
    assert 'href="/"' in response.text  # a way back
    assert response.headers["retry-after"] == "60"
    assert "content-security-policy" in response.headers  # the 429 passes through the security-headers middleware like any response


def test_anything_else_gets_json(client):
    exhaust_randomize(client)

    response = client.post("/randomize", headers={"accept": "application/json"})

    assert response.status_code == 429
    assert response.json() == {"detail": "Too many requests"}
    assert response.headers["retry-after"] == "60"


def test_the_429_does_not_start_a_session_or_touch_the_login(client):
    exhaust_randomize(client)

    response = client.post("/randomize", headers=BROWSER)

    assert "set-cookie" not in response.headers


def test_a_missing_page_is_still_the_themed_404(client):
    """RateLimitExceeded and the 404 both ride on Starlette's HTTPException; the 429 handler must not have displaced the 404 one."""
    response = client.get("/no-such-page", headers=BROWSER)

    assert response.status_code == 404
    assert "Page not found" in response.text
