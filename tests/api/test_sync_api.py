"""HTTP-level tests for POST /games/refresh: cooldown, concurrency cap and Steam failures.

Steam is replaced by a stub (`app.routers.library.get_owned_games`), so these never touch the network.
"""

import asyncio
import logging

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.routers import library
from app.db import crud
from app.db.session import Base, get_db
from app.main import app
from app.db.models import User
from app.steam.client import Game as SteamGame
from app.steam import client as steam_client
from app.steam.client import SteamRequestError, SteamUnavailableError

BROWSER = {"accept": "text/html,application/xhtml+xml"}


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
def steam(monkeypatch):
    """Stub Steam.
    `state["calls"]` counts library fetches; set `state["error"]` to make the next fetches fail."""
    state = {"calls": 0, "error": None, "games": [SteamGame(appid=10, name="Half-Life"), SteamGame(appid=20, name="Portal")]}

    async def fake_owned(steamid, api_key):
        state["calls"] += 1
        if state["error"]:
            raise state["error"]
        return state["games"]

    async def no_name(steamid, api_key):
        return None

    monkeypatch.setattr("app.routers.library.get_owned_games", fake_owned)
    monkeypatch.setattr("app.routers.common.get_persona_name", no_name)
    return state


@pytest.fixture
def client(db, steam):
    # A cookie only counts as a login if the user exists in the database (see routers.common.current_steamid),
    # so create the account the tests log in as, the way a real Steam login would have.
    crud.get_or_create_user(db, "steam1")
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app, follow_redirects=False)
    app.dependency_overrides.clear()


def test_refresh_requires_login(client):
    assert client.post("/games/refresh").headers["location"] == "/"


def test_refresh_fetches_and_stores_the_library(client, db, steam, login_as):
    login_as(client, "steam1")

    response = client.post("/games/refresh")

    assert response.status_code == 303 and response.headers["location"] == "/"
    assert {g.name for g in crud.get_user_games(db, "steam1")} == {"Half-Life", "Portal"}


def test_a_second_refresh_inside_the_cooldown_never_calls_steam(client, steam, login_as):
    login_as(client, "steam1")
    client.post("/games/refresh")

    response = client.post("/games/refresh")

    assert steam["calls"] == 1
    assert response.headers["location"].startswith("/?notice=sync_cooldown&wait=")


def test_the_cooldown_message_is_shown_on_the_index_page(client, steam, login_as):
    login_as(client, "steam1")
    client.post("/games/refresh")

    html = client.get("/?notice=sync_cooldown&wait=7", headers=BROWSER).text

    assert "again in about 7 min" in html


def test_unknown_notices_and_a_garbage_wait_are_ignored(client, login_as):
    login_as(client, "steam1")

    html = client.get("/?notice=<script>alert(1)</script>&wait=abc", headers=BROWSER).text

    assert "<script>alert(1)</script>" not in html
    # By the dialogs' ids, not by their wording: the wishlist panel keeps its own strings (data-* attributes) on every signed-in page, some of them the same words.
    assert 'id="sync-cooldown-dialog"' not in html and 'id="steam-unavailable-dialog"' not in html and "data-auto-open" not in html


def test_steam_being_down_shows_a_message_and_does_not_burn_the_cooldown(client, db, steam, login_as):
    login_as(client, "steam1")
    steam["error"] = SteamUnavailableError("down")

    first = client.post("/games/refresh")
    assert first.headers["location"] == "/?notice=steam_unavailable"
    assert "Steam isn't answering" in client.get("/?notice=steam_unavailable", headers=BROWSER).text

    steam["error"] = None  # Steam recovers; the user may retry immediately
    second = client.post("/games/refresh")
    assert second.headers["location"] == "/"
    assert steam["calls"] == 2


def test_an_unexpected_failure_also_gives_the_cooldown_back(db, steam, login_as):
    login_as_client = TestClient(app, follow_redirects=False, raise_server_exceptions=False)
    crud.get_or_create_user(db, "steam1")
    app.dependency_overrides[get_db] = lambda: db
    try:
        login_as(login_as_client, "steam1")
        steam["error"] = RuntimeError("bug")

        response = login_as_client.post("/games/refresh")

        assert response.status_code == 500
        db.expire_all()
        assert db.get(User, "steam1").last_synced_at is None
    finally:
        app.dependency_overrides.clear()


def test_when_every_sync_slot_is_taken_the_user_is_told_to_retry_without_touching_steam(client, steam, login_as, monkeypatch):
    login_as(client, "steam1")
    full = asyncio.Semaphore(0)  # no free slot
    monkeypatch.setattr(library, "_sync_slots", full)

    response = client.post("/games/refresh")

    assert response.headers["location"] == "/?notice=sync_busy"
    assert steam["calls"] == 0


def test_a_busy_refusal_does_not_start_the_users_cooldown(client, db, steam, login_as, monkeypatch):
    login_as(client, "steam1")
    monkeypatch.setattr(library, "_sync_slots", asyncio.Semaphore(0))

    client.post("/games/refresh")

    db.expire_all()
    user = db.get(User, "steam1")
    assert user is None or user.last_synced_at is None


# ---- Steam refusing OUR request (typically a wrong or revoked API key) ----------------------------------------------------------------


def test_a_rejected_api_key_shows_a_themed_page_not_a_bare_500(client, steam, login_as):
    login_as(client, "steam1")
    steam["error"] = SteamRequestError(403)

    response = client.post("/games/refresh", headers=BROWSER)

    assert response.status_code == 500  # a monitor must see it; this is not the 503 "Steam isn't answering" kind of problem
    assert "text/html" in response.headers["content-type"]
    assert "Something is wrong on our side" in response.text
    assert 'href="/"' in response.text  # a way back
    assert "content-security-policy" in response.headers  # passes through the security-headers middleware like any response


def test_the_rejected_key_page_gives_nothing_away_and_offers_no_pointless_retry(client, steam, login_as):
    login_as(client, "steam1")
    steam["error"] = SteamRequestError(403)

    page = client.post("/games/refresh", headers=BROWSER).text.lower()

    for secret in ("api key", "api_key", "steam_api_key", "test-key", "403"):
        assert secret not in page
    assert "/auth/steam/login" not in page  # the outage page offers "Try again"; here trying again does not help until we fix it
    assert "few minutes" not in page  # that is the outage wording


def test_a_rejected_key_answers_non_browsers_with_json(client, steam, login_as):
    login_as(client, "steam1")
    steam["error"] = SteamRequestError(401)

    response = client.post("/games/refresh", headers={"accept": "application/json"})

    assert response.status_code == 500
    assert response.json() == {"detail": "Steam is not available to this server right now"}


def test_a_rejected_key_does_not_burn_the_cooldown(client, steam, login_as):
    login_as(client, "steam1")
    steam["error"] = SteamRequestError(403)
    assert client.post("/games/refresh", headers=BROWSER).status_code == 500

    steam["error"] = None  # the owner fixed the key; the user may fetch immediately
    second = client.post("/games/refresh")

    assert second.headers["location"] == "/"
    assert steam["calls"] == 2


def test_a_rejected_key_is_logged_as_an_error_without_the_key(client, db, monkeypatch, caplog, login_as):
    """Runs the REAL get_owned_games against a fake 403 whose request URL contains the key, the way httpx builds it,
    so this fails if the key could reach the page or the log through the original exception."""

    async def refuse(self, url, **kwargs):
        return httpx.Response(403, request=httpx.Request("GET", url, params=kwargs["params"]))

    monkeypatch.setattr("app.routers.library.get_owned_games", steam_client.get_owned_games)
    monkeypatch.setattr(httpx.AsyncClient, "get", refuse)
    login_as(client, "steam1")

    with caplog.at_level(logging.ERROR):
        response = client.post("/games/refresh", headers=BROWSER)

    assert response.status_code == 500
    errors = [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert any("HTTP 403" in record.getMessage() for record in errors)  # the owner can tell what happened
    assert "test-key" not in caplog.text  # ... but the key is in neither the log
    assert "test-key" not in response.text  # ... nor the page


def test_other_exceptions_are_still_not_swallowed_by_that_handler(client, steam, login_as):
    """Only a refusal from Steam gets the themed page; a genuine bug must stay loud."""
    login_as(client, "steam1")
    steam["error"] = RuntimeError("a bug")

    with pytest.raises(RuntimeError, match="a bug"):
        client.post("/games/refresh", headers=BROWSER)