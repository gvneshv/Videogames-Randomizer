"""The library's "Pick a game for me": a JSON answer that the page shows in a dialog (static/js/wishlist.js), no page of its own."""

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
    app.dependency_overrides[get_db] = lambda: db
    c = TestClient(app, follow_redirects=False)
    login_as(c, ME)
    yield c
    app.dependency_overrides.clear()


def _own(db, *appids):
    crud.upsert_owned_games(db, ME, [SteamGame(appid=n, name=f"Game {n}") for n in appids])


def test_it_answers_with_the_game_as_json(client, db):
    _own(db, 10)

    response = client.post("/randomize")

    assert response.status_code == 200
    assert response.json() == {"appid": 10, "name": "Game 10"}


def test_it_only_picks_ticked_games(client, db):
    _own(db, 10, 20, 30)
    crud.set_included(db, ME, [10, 30], False)

    assert {client.post("/randomize").json()["appid"] for _ in range(20)} == {20}


def test_a_hidden_game_is_never_picked(client, db):
    _own(db, 10, 20)
    crud.set_hidden(db, ME, [10], True)

    assert {client.post("/randomize").json()["appid"] for _ in range(20)} == {20}


def test_no_library_at_all_is_told_apart_from_nothing_ticked(client, db):
    response = client.post("/randomize")
    assert response.status_code == 404 and response.json()["detail"] == "no_games"

    _own(db, 10)
    crud.set_included(db, ME, [10], False)
    response = client.post("/randomize")
    assert response.status_code == 404 and response.json()["detail"] == "none_included"


def test_someone_who_is_not_logged_in_is_refused(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        assert TestClient(app).post("/randomize").status_code == 401
    finally:
        app.dependency_overrides.clear()
