"""The achievement endpoints over HTTP, and the places that earn a badge: who may call them, what they answer, and that each hook fires."""

import asyncio
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, update
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.achievements.catalogue import CHOSEN_ONE_KEPT_PROMISES
from app.config import settings
from app.db import crud
from app.db.models import GameDetails, User
from app.db.session import Base, get_db
from app.main import app
from app.routers import library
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

# ---- "rattle": a completed game rated PEGI 3 or 7 ----------------------------------------------------------------------------------------


@pytest.fixture
def store(monkeypatch):
    """A stand-in for the store website: set `ratings[appid]`, then read `asked` to see which games were looked up."""
    ratings, asked = {}, []

    async def page(appid):
        asked.append(appid)
        return {"pegi": ratings.get(appid)}

    monkeypatch.setattr(library, "get_store_page", page)
    return SimpleNamespace(ratings=ratings, asked=asked)


def _store_rating(db, appid, info):
    db.add(GameDetails(appid=appid, info=info))
    db.commit()


def _complete(client, *appids):
    response = client.post("/games/completed", json={"complete": list(appids), "uncomplete": []})
    assert response.status_code == 200
    return response


@pytest.mark.parametrize(("rating", "earned"), [("3", True), ("7", True), ("12", False), ("16", False), ("18", False), (None, False)])
def test_completing_a_game_asks_the_store_and_only_pegi_3_and_7_earn_the_rattle(client, store, rating, earned):
    store.ratings[10] = rating

    _complete(client, 10)

    assert store.asked == [10]
    assert ("rattle" in _keys_of(client)) is earned


@pytest.mark.parametrize(("rating", "earned"), [("3", True), ("7", True), ("12", False), (None, False)])
def test_a_stored_rating_is_counted_and_not_asked_again(client, db, store, rating, earned):
    _store_rating(db, 10, {"page": {"pegi": rating}})

    _complete(client, 10)

    assert store.asked == []
    assert ("rattle" in _keys_of(client)) is earned


def test_a_game_completed_before_the_badge_existed_counts_from_its_stored_rating(client, db, store):
    crud.set_completed(db, ME, [20], True)
    _store_rating(db, 20, {"page": {"pegi": "3"}})

    assert "rattle" in _keys_of(client)


def test_a_stored_rating_of_a_game_that_is_not_completed_earns_nothing(client, db, store):
    _store_rating(db, 10, {"page": {"pegi": "3"}})

    assert "rattle" not in _keys_of(client)


def test_somebody_elses_completion_earns_me_nothing(client, db, store):
    crud.upsert_owned_games(db, OTHER, [SteamGame(appid=10, name="Game 10")])
    crud.set_completed(db, OTHER, [10], True)
    _store_rating(db, 10, {"page": {"pegi": "3"}})

    assert "rattle" not in _keys_of(client)


@pytest.mark.parametrize("info", [None, {}, {"page": None}, {"page": {"metacritic": 90}}])
def test_a_stored_row_without_a_rating_answer_is_asked_about(client, db, store, info):
    _store_rating(db, 10, info)
    store.ratings[10] = "3"

    _complete(client, 10)

    assert store.asked == [10] and "rattle" in _keys_of(client)


def test_a_game_that_is_not_mine_is_never_looked_up(client, store):
    store.ratings[999] = "3"

    _complete(client, 999)

    assert store.asked == [] and "rattle" not in _keys_of(client)


def test_un_completing_looks_nothing_up(client, store):
    client.post("/games/completed", json={"complete": [], "uncomplete": [10]})

    assert store.asked == []


def test_a_game_completed_and_un_completed_in_one_request_earns_nothing(client, store):
    """`uncomplete` wins, so there is no completed game to reward."""
    store.ratings[10] = "3"

    client.post("/games/completed", json={"complete": [10], "uncomplete": [10]})

    assert store.asked == [] and "rattle" not in _keys_of(client)


def test_holding_the_rattle_already_costs_no_more_calls(client, store):
    store.ratings[10] = "3"
    _complete(client, 10)

    _complete(client, 20)

    assert store.asked == [10]


def test_one_request_looks_up_a_bounded_number_of_games(client, db, store):
    crud.upsert_owned_games(db, ME, [SteamGame(appid=n, name=f"Game {n}") for n in (30, 40, 50)])

    _complete(client, 10, 20, 30, 40, 50)

    assert store.asked == [10, 20, 30]


def test_a_store_that_does_not_answer_leaves_the_completion_alone(client, monkeypatch):
    async def silent(appid):
        return None

    monkeypatch.setattr(library, "get_store_page", silent)

    assert _complete(client, 10).json()["pool_size"] == 1
    assert "rattle" not in _keys_of(client)


def test_a_slow_store_is_abandoned_and_the_completion_still_succeeds(client, monkeypatch):
    async def slow(appid):
        await asyncio.sleep(30)
        return {"pegi": "3"}

    monkeypatch.setattr(library, "get_store_page", slow)
    monkeypatch.setattr(library, "PEGI_WAIT_SECONDS", 0.05)
    started = time.monotonic()

    assert _complete(client, 10).json()["pool_size"] == 1

    assert time.monotonic() - started < 10
    assert "rattle" not in _keys_of(client)