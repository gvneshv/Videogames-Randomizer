"""HTTP-level tests for the library checklist (GET / and POST /games/inclusion).

The app reads the logged-in user from a signed session cookie, and the only way to get one normally is a live Steam login.
`login_as` below forges the cookie with the test secret instead, mirroring how Starlette's SessionMiddleware signs it.
If Starlette changes its cookie format, this helper is the one place to update.
"""

import base64
import json
import re

import pytest
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import crud
from app.db import Base, get_db
from app.main import app
from app.steam_client import Game as SteamGame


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
    yield TestClient(app)
    app.dependency_overrides.clear()


def login_as(client: TestClient, steamid: str) -> None:
    payload = base64.b64encode(json.dumps({"steamid": steamid}).encode("utf-8"))
    client.cookies.set("session", TimestampSigner("test-secret").sign(payload).decode("utf-8"))


@pytest.fixture
def two_games(db):
    crud.get_or_create_user(db, "steam1")
    crud.upsert_owned_games(db, "steam1", [SteamGame(appid=10, name="Half-Life"), SteamGame(appid=20, name="Portal")])


def test_inclusion_requires_login(client):
    response = client.post("/games/inclusion", json={"exclude": [10]})
    assert response.status_code == 401


def test_inclusion_applies_batch_and_reports_pool_size(client, two_games):
    login_as(client, "steam1")

    response = client.post("/games/inclusion", json={"exclude": [10, 20]})
    assert response.status_code == 200
    assert response.json() == {"updated": 2, "pool_size": 0}

    response = client.post("/games/inclusion", json={"include": [20]})
    assert response.json() == {"updated": 1, "pool_size": 1}


def test_inclusion_rejects_non_integer_ids(client, two_games):
    login_as(client, "steam1")
    response = client.post("/games/inclusion", json={"exclude": ["not-an-id"]})
    assert response.status_code == 422


def test_index_renders_checkbox_state_from_the_database(client, two_games):
    login_as(client, "steam1")
    client.post("/games/inclusion", json={"exclude": [20]})

    html = client.get("/").text
    inputs = {m.group(1): m.group(0) for m in re.finditer(r'<input type="checkbox" value="(\d+)"[^>]*>', html)}

    assert "checked" in inputs["10"]
    assert "checked" not in inputs["20"]


def test_randomize_with_everything_unticked_still_shows_the_library(client, two_games):
    login_as(client, "steam1")
    client.post("/games/inclusion", json={"exclude": [10, 20]})

    html = client.post("/randomize").text

    assert "Every game is unticked" in html
    assert 'id="library"' in html  # the user can fix it without leaving the page