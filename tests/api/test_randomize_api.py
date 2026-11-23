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


# ---- limited to the open folders ----------------------------------------------------------------------------------------------------------


def _folder(db, name, appids, steamid=ME):
    """A folder of this person's with these games in it (for the other person, pass their steamid)."""
    folder_id = crud.create_folder(db, steamid, name, max_folders=20).id
    crud.set_folder_members(db, steamid, folder_id, appids, True)
    return folder_id


@pytest.fixture
def pool(client, monkeypatch):
    """Ask for a pick and return the appids the server chose FROM (sorted), not the random winner: exact, and far below the 30 per minute the limit allows."""
    from app.routers import pages

    def ask(body=None, **kwargs):
        seen: list[int] = []

        def spy(games):
            seen.extend(game.appid for game in games)
            return games[0]

        monkeypatch.setattr(pages, "pick_random_game", spy)
        response = client.post("/randomize", json=body, **kwargs) if body is not None else client.post("/randomize", **kwargs)
        assert response.status_code == 200, response.text
        return sorted(seen)

    return ask


def test_with_folders_it_picks_only_from_their_games(db, pool):
    _own(db, 10, 20, 30, 40)
    one = _folder(db, "One", [10, 20])

    assert pool({"folder_ids": [one]}) == [10, 20]


def test_several_folders_are_one_pool_and_a_game_in_two_counts_once(db, pool):
    _own(db, 10, 20, 30, 40)
    one, two = _folder(db, "One", [10, 20]), _folder(db, "Two", [20, 30])

    assert pool({"folder_ids": [one, two]}) == [10, 20, 30]


def test_a_folder_does_not_override_unticked_completed_or_hidden(db, pool):
    _own(db, 10, 20, 30, 40)
    one = _folder(db, "One", [10, 20, 30, 40])
    crud.set_included(db, ME, [10], False)
    crud.set_completed(db, ME, [20], True)
    crud.set_hidden(db, ME, [30], True)

    assert pool({"folder_ids": [one]}) == [40]


def test_no_folders_means_the_whole_library(db, pool):
    _own(db, 10, 20)
    _folder(db, "One", [10])

    assert pool({"folder_ids": []}) == [10, 20]
    assert pool({}) == [10, 20]
    assert pool(headers={"Content-Type": "application/json"}) == [10, 20]  # what the page sends when no folder is open: no body at all
    assert pool() == [10, 20]


def test_the_winner_comes_from_the_folders_games(client, db):
    _own(db, 10, 20, 30)
    one = _folder(db, "One", [20])

    assert client.post("/randomize", json={"folder_ids": [one]}).json() == {"appid": 20, "name": "Game 20"}


def test_folders_that_hold_nothing_pickable_have_their_own_answer(client, db):
    _own(db, 10, 20)
    one = _folder(db, "One", [10])
    crud.set_included(db, ME, [10], False)

    response = client.post("/randomize", json={"folder_ids": [one]})

    assert response.status_code == 404 and response.json()["detail"] == "folder_none_included"
    assert client.post("/randomize").json()["appid"] == 20  # the library itself still has a game to pick


def test_an_empty_folder_is_told_apart_from_a_missing_one(client, db):
    _own(db, 10)
    empty = crud.create_folder(db, ME, "Empty", max_folders=20).id

    assert client.post("/randomize", json={"folder_ids": [empty]}).json()["detail"] == "folder_none_included"
    assert client.post("/randomize", json={"folder_ids": [999_999]}).json()["detail"] == "folder_not_found"


def test_someone_elses_folder_answers_like_one_that_does_not_exist(client, db):
    _own(db, 10)
    crud.get_or_create_user(db, "76561198000000002")
    crud.upsert_owned_games(db, "76561198000000002", [SteamGame(appid=10, name="Game 10")])
    theirs = _folder(db, "Theirs", [10], steamid="76561198000000002")

    response = client.post("/randomize", json={"folder_ids": [theirs]})

    assert response.status_code == 404 and response.json()["detail"] == "folder_not_found"


def test_the_ids_must_be_numbers(client, db):
    _own(db, 10)

    assert client.post("/randomize", json={"folder_ids": ["x"]}).status_code == 422