"""HTTP-level tests for POST /games/refresh: cooldown, concurrency cap and Steam failures.

Steam is replaced by a stub (`app.routers.library.get_owned_games`), so these never touch the network.
"""

import asyncio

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
from app.steam.client import SteamUnavailableError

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
    assert "min.</p>" not in html and "Steam isn't answering" not in html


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