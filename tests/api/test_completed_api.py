"""The Completed toggle over HTTP: its endpoint, and what the main page shows for a completed game."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.db import crud
from app.db.session import Base, get_db
from app.main import app
from app.steam.client import Game as SteamGame

BROWSER = {"accept": "text/html"}
ME = "76561198000000001"


@pytest.fixture
def db(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    monkeypatch.setattr(settings, "media_dir", str(tmp_path / "media"))
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client(db, login_as):
    crud.get_or_create_user(db, ME)
    crud.upsert_owned_games(db, ME, [SteamGame(appid=n, name=f"Game {n}") for n in (10, 20, 30)])
    app.dependency_overrides[get_db] = lambda: db
    c = TestClient(app, follow_redirects=False)
    login_as(c, ME)
    yield c
    app.dependency_overrides.clear()


def test_requires_login(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        assert TestClient(app).post("/games/completed", json={"complete": [10]}).status_code == 401
    finally:
        app.dependency_overrides.clear()


def test_completing_a_game_reports_the_smaller_pool(client):
    response = client.post("/games/completed", json={"complete": [10]})

    assert response.status_code == 200
    assert response.json() == {"updated": 1, "pool_size": 2}


def test_uncompleting_restores_the_pool(client):
    client.post("/games/completed", json={"complete": [10, 20]})

    assert client.post("/games/completed", json={"uncomplete": [10]}).json()["pool_size"] == 2


def test_the_page_marks_a_completed_game_and_counts_the_pool_without_it(client):
    client.post("/games/completed", json={"complete": [10]})

    html = client.get("/", headers=BROWSER).text

    assert html.count('class="completed"') == 1
    assert 'data-complete-appid="10" aria-pressed="true"' in html
    assert 'data-complete-appid="20" aria-pressed="false"' in html
    assert '<span class="badge" id="pool-count">2</span>' in html


def test_a_completed_game_is_never_picked_and_a_pool_of_only_completed_games_says_so(client):
    client.post("/games/completed", json={"complete": [10, 20]})
    for _ in range(15):
        assert "Game 30" in client.post("/randomize", headers=BROWSER).text

    client.post("/games/completed", json={"complete": [30]})
    assert "unticked or marked completed" in client.post("/randomize", headers=BROWSER).text


def test_a_garbage_body_is_refused(client):
    assert client.post("/games/completed", json={"complete": ["x"]}).status_code == 422
