"""The achievement endpoints over HTTP, and the places that earn a badge: who may call them, what they answer, and that each hook fires."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, update
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.achievements.catalogue import CHOSEN_ONE_KEPT_PROMISES
from app.config import settings
from app.db import crud
from app.db.models import User
from app.db.session import Base, get_db
from app.main import app
from app.steam.client import Game as SteamGame

ME = "76561198000000001"
OTHER = "76561198000000002"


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
    for steamid in (ME, OTHER):
        crud.get_or_create_user(db, steamid)
    crud.upsert_owned_games(db, ME, [SteamGame(appid=n, name=f"Game {n}") for n in (10, 20)])
    app.dependency_overrides[get_db] = lambda: db
    c = TestClient(app, follow_redirects=False)
    login_as(c, ME)
    yield c
    app.dependency_overrides.clear()


def _keys(client):
    return [item["key"] for item in client.get("/achievements").json()["achievements"]]


def test_every_endpoint_needs_a_login(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        anonymous = TestClient(app)
        assert anonymous.get("/achievements").status_code == 401
        assert anonymous.post("/achievements/seen", json={"keys": []}).status_code == 401
        assert anonymous.post("/achievements/konami").status_code == 401
    finally:
        app.dependency_overrides.clear()


def test_reading_awards_what_the_counters_add_up_to(client, db):
    db.execute(update(User).where(User.steamid == ME).values(promises_kept=5))
    db.commit()

    items = client.get("/achievements").json()["achievements"]

    kept = next(item for item in items if item["key"] == "kept")
    assert kept["tier"] == 2 and kept["new"] is True and kept["progress"]["next_at"] == 10
    assert "library" in [item["key"] for item in items]  # two games earn the first library step


def test_a_read_does_not_clear_the_notice_but_seen_does(client, db):
    db.execute(update(User).where(User.steamid == ME).values(promises_kept=1))
    db.commit()
    assert client.get("/achievements").json()["achievements"][0]["new"] is True
    assert client.get("/achievements").json()["achievements"][0]["new"] is True

    assert client.post("/achievements/seen", json={"keys": ["kept", "library"]}).json() == {"marked": 2}

    assert all(item["new"] is False for item in client.get("/achievements").json()["achievements"])


def test_the_seen_list_is_bounded(client):
    assert client.post("/achievements/seen", json={"keys": ["x"] * 33}).status_code == 422


def test_the_konami_claim_is_new_once_and_shows_in_the_list(client):
    assert client.post("/achievements/konami").json() == {"new": True}
    assert client.post("/achievements/konami").json() == {"new": False}
    assert "konami" in _keys(client)


def test_nothing_leaks_between_people(client, db, login_as):
    client.post("/achievements/konami")
    other = TestClient(app, follow_redirects=False)
    login_as(other, OTHER)

    assert "konami" not in _keys(other)


def test_the_first_pick_earns_the_jewel_and_a_pick_with_nothing_to_pick_does_not(client, db):
    assert client.post("/randomize").status_code == 200
    assert "first_pick" in _keys(client)


def test_a_failed_pick_earns_nothing(db, login_as):
    crud.get_or_create_user(db, ME)
    app.dependency_overrides[get_db] = lambda: db
    try:
        c = TestClient(app, follow_redirects=False)
        login_as(c, ME)
        assert c.post("/randomize").status_code == 404  # nothing to pick from
        assert "first_pick" not in [item["key"] for item in c.get("/achievements").json()["achievements"]]
    finally:
        app.dependency_overrides.clear()


def test_the_first_folder_earns_the_statue(client):
    assert "first_folder" not in _keys(client)
    assert client.post("/folders", json={"name": "Backlog"}).status_code in (200, 201)
    assert "first_folder" in _keys(client)


def test_deleting_the_account_data_removes_the_rows(client, db):
    client.post("/achievements/konami")

    crud.delete_user(db, ME)

    from sqlalchemy import select

    from app.db.models import UserAchievement

    assert db.scalars(select(UserAchievement)).all() == []


def _keys_of(client):
    return {item["key"] for item in client.get("/achievements").json()["achievements"]}


def _keep_a_promise(client, appid):
    assert client.post(f"/games/{appid}/lock").status_code == 200
    assert client.post("/games/completed", json={"complete": [appid], "uncomplete": []}).json()["kept"] >= 1


def test_taking_back_a_kept_promise_earns_et_tu_brute_and_only_then(client):
    _keep_a_promise(client, 10)
    assert "dishonor" not in _keys_of(client)

    client.post("/games/completed", json={"complete": [], "uncomplete": [10]})

    items = {item["key"]: item for item in client.get("/achievements").json()["achievements"]}
    assert items["dishonor"]["name"] == "Et tu, Brute?" and items["dishonor"]["new"] is True


def test_un_completing_a_game_that_was_never_a_promise_is_just_un_completing(client):
    client.post("/games/completed", json={"complete": [20], "uncomplete": []})
    client.post("/games/completed", json={"complete": [], "uncomplete": [20]})

    assert "dishonor" not in _keys_of(client)


def test_a_chosen_one_who_cheats_gets_the_deceived_badge_and_the_list_pages_through_each_badge(client, db):
    db.execute(update(User).where(User.steamid == ME).values(promises_kept=CHOSEN_ONE_KEPT_PROMISES - 1))
    db.commit()
    _keep_a_promise(client, 10)
    assert "chosen_one" in _keys_of(client)

    client.post("/games/completed", json={"complete": [], "uncomplete": [10]})

    items = {item["key"]: item for item in client.get("/achievements").json()["achievements"]}
    assert {"chosen_one", "dishonor", "deceived"} <= set(items)
    assert items["deceived"]["name"] == "I was the more deceived"
    assert [step["tier"] for step in items["kept"]["history"]] == list(range(1, items["kept"]["tier"] + 1))