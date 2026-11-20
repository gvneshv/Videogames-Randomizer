"""The wishlist endpoints over HTTP: login, the list, the fetch (cooldown, slots, every Steam failure), ticks, "Next I'm buying" and "Bought".

Steam is replaced by stubs (`app.routers.wishlist.get_wishlist`, `get_store_items`, `get_owned_games`), so these never touch the network.
"""

import asyncio
import datetime
import logging

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.db import crud
from app.db.models import User, UserGame, WishlistGame
from app.db.session import Base, get_db
from app.main import app
from app.routers import wishlist
from app.steam.client import Game as SteamGame
from app.steam.client import SteamRequestError, SteamUnavailableError, StoreItem, WishlistAccessError, WishlistEntry

ME = "76561198000000001"
OTHER = "76561198000000002"


def when(n: int) -> datetime.datetime:
    return datetime.datetime(2026, 1, 1) + datetime.timedelta(days=n)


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
def steam(monkeypatch):
    """Stub Steam.
    `state` holds what each call answers and counts the calls; set `state["error"]` / `["items_error"]` / `["library_error"]` to make them fail."""
    state = {
        "wishlist": [WishlistEntry(10, 0, when(1)), WishlistEntry(20, 3, when(2))],
        "items": {10: StoreItem(10, "Half-Life", 999), 20: StoreItem(20, "Portal", None)},
        "library": [SteamGame(appid=30, name="Owned")],
        "error": None,
        "items_error": None,
        "library_error": None,
        "wishlist_calls": 0,
        "items_calls": [],
        "library_calls": 0,
    }

    async def fake_wishlist(steamid, api_key):
        state["wishlist_calls"] += 1
        if state["error"]:
            raise state["error"]
        return state["wishlist"]

    async def fake_items(appids):
        state["items_calls"].append(list(appids))
        if state["items_error"]:
            raise state["items_error"]
        return [state["items"][a] for a in appids if a in state["items"]]

    async def fake_library(steamid, api_key):
        state["library_calls"] += 1
        if state["library_error"]:
            raise state["library_error"]
        return state["library"]

    monkeypatch.setattr("app.routers.wishlist.get_wishlist", fake_wishlist)
    monkeypatch.setattr("app.routers.wishlist.get_store_items", fake_items)
    monkeypatch.setattr("app.routers.wishlist.get_owned_games", fake_library)
    return state


@pytest.fixture
def client(db, steam, login_as):
    for steamid in (ME, OTHER):
        crud.get_or_create_user(db, steamid)
    app.dependency_overrides[get_db] = lambda: db
    c = TestClient(app, follow_redirects=False)
    login_as(c, ME)
    yield c
    app.dependency_overrides.clear()


def fetch(client):
    return client.post("/wishlist/fetch")


def listed(client) -> dict:
    return client.get("/wishlist").json()


# ---- login -----------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("get", "/wishlist", None),
        ("post", "/wishlist/fetch", None),
        ("post", "/wishlist/ticks", {"tick": [1]}),
        ("post", "/wishlist/pick", None),
        ("post", "/wishlist/bought", {"appid": 1}),
    ],
)
def test_every_endpoint_requires_login_and_calls_nobody(db, steam, method, path, body):
    app.dependency_overrides[get_db] = lambda: db
    try:
        response = getattr(TestClient(app), method)(path, **({"json": body} if body is not None else {}))
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 401
    assert steam["wishlist_calls"] == 0 and steam["library_calls"] == 0 and steam["items_calls"] == []


# ---- the list --------------------------------------------------------------------------------------------------------------------


def test_before_the_first_fetch_the_list_is_empty_and_says_never_fetched(client):
    body = listed(client)

    assert body == {"fetched_at": None, "max": 1000, "games": []}


def test_a_fetch_fills_the_list_alphabetically_with_prices_and_dates(client):
    response = fetch(client)

    assert response.status_code == 200
    assert {k: response.json()[k] for k in ("count", "added", "removed", "truncated")} == {"count": 2, "added": 2, "removed": 0, "truncated": False}
    body = listed(client)
    assert body["fetched_at"] == response.json()["fetched_at"] and body["fetched_at"].endswith("Z")
    assert body["games"] == [
        {"appid": 10, "name": "Half-Life", "priority": 0, "date_added": "2026-01-02T00:00:00Z", "ticked": True, "price_usd_cents": 999, "price": "$9.99"},
        {"appid": 20, "name": "Portal", "priority": 3, "date_added": "2026-01-03T00:00:00Z", "ticked": True, "price_usd_cents": None, "price": None},
    ]


def test_a_wishlist_fetched_empty_is_not_never_fetched(client, steam):
    steam["wishlist"], steam["items"] = [], {}

    assert fetch(client).status_code == 200

    body = listed(client)
    assert body["games"] == [] and body["fetched_at"] is not None


def test_nobody_sees_anothers_wishlist(client, db, steam):
    fetch(client)
    crud.sync_wishlist(db, OTHER, [WishlistEntry(99, 0, when(5))], [StoreItem(99, "Secret", 1)], cap=1000)

    assert [g["appid"] for g in listed(client)["games"]] == [10, 20]
    assert "Secret" not in client.get("/wishlist").text


# ---- the fetch -------------------------------------------------------------------------------------------------------------------


def test_the_cooldown_answers_429_with_the_seconds_and_calls_nobody(client, steam):
    assert fetch(client).status_code == 200
    calls = (steam["wishlist_calls"], list(steam["items_calls"]))

    response = fetch(client)

    assert response.status_code == 429
    body = response.json()
    assert body["detail"] == "cooldown" and 0 < body["retry_after"] <= settings.wishlist_cooldown_seconds
    assert response.headers["retry-after"] == str(body["retry_after"])
    assert (steam["wishlist_calls"], steam["items_calls"]) == calls


def test_a_fetch_after_the_cooldown_goes_through_and_keeps_the_ticks(client, db, monkeypatch):
    fetch(client)
    client.post("/wishlist/ticks", json={"untick": [10]})
    monkeypatch.setattr(settings, "wishlist_cooldown_seconds", 0)

    assert fetch(client).status_code == 200

    assert {g["appid"]: g["ticked"] for g in listed(client)["games"]} == {10: False, 20: True}


def test_the_library_clock_does_not_hold_the_wishlist_back(client, db):
    crud.claim_sync(db, ME, settings.sync_cooldown_seconds)  # a library fetch a moment ago
    assert fetch(client).status_code == 200


def test_only_games_that_will_be_stored_are_asked_about(client, steam, monkeypatch):
    steam["wishlist"] = [WishlistEntry(n, 0, when(n)) for n in range(1, 6)]
    monkeypatch.setattr(settings, "max_wishlist_per_user", 3)

    response = fetch(client)

    assert response.json()["truncated"] is True and response.json()["count"] == 3
    assert sorted(steam["items_calls"][0]) == [3, 4, 5]  # the newest three; the others cost no store call


def test_an_outage_answers_503_and_does_not_burn_the_cooldown(client, steam):
    steam["error"] = SteamUnavailableError("HTTP 503")
    response = fetch(client)
    assert response.status_code == 503 and response.json()["detail"] == "steam_unavailable"
    assert listed(client)["fetched_at"] is None

    steam["error"] = None
    assert fetch(client).status_code == 200  # straight away: the failed try did not count


def test_an_outage_in_the_second_call_stores_nothing_and_keeps_the_old_list(client, steam, monkeypatch):
    fetch(client)
    before = listed(client)
    monkeypatch.setattr(settings, "wishlist_cooldown_seconds", 0)
    steam["wishlist"] = [WishlistEntry(77, 0, when(7))]
    steam["items_error"] = SteamUnavailableError("HTTP 500")

    response = fetch(client)

    assert response.status_code == 503
    assert listed(client) == before  # the list is the one from before: half an answer is never stored


def test_a_wishlist_steam_will_not_show_answers_502_and_logs_the_number_not_the_key(client, steam, caplog):
    caplog.set_level(logging.DEBUG)
    steam["error"] = WishlistAccessError("15")

    response = fetch(client)

    assert response.status_code == 502 and response.json()["detail"] == "wishlist_unreadable"
    assert "eresult 15" in caplog.text and settings.steam_api_key not in caplog.text
    assert listed(client)["fetched_at"] is None  # not burnt either


def test_a_rejected_request_is_our_bug_so_it_answers_500_logs_an_error_and_does_not_burn_the_cooldown(client, steam, caplog):
    steam["error"] = SteamRequestError(403)

    response = fetch(client)

    assert response.status_code == 500
    assert "HTTP 403" in caplog.text and settings.steam_api_key not in caplog.text
    steam["error"] = None
    assert fetch(client).status_code == 200  # once the key is fixed, the first press works


def test_a_busy_server_refuses_with_503_and_does_not_claim_the_cooldown(client, steam, monkeypatch):
    full = asyncio.Semaphore(1)
    asyncio.run(full.acquire())
    monkeypatch.setattr(wishlist, "_slots", full)

    response = fetch(client)

    assert response.status_code == 503 and response.json()["detail"] == "busy" and steam["wishlist_calls"] == 0
    monkeypatch.setattr(wishlist, "_slots", asyncio.Semaphore(4))
    assert fetch(client).status_code == 200  # the refused press did not use up the turn


def test_a_second_person_fetching_is_not_held_back_by_the_first(client, db, login_as):
    assert fetch(client).status_code == 200
    other = TestClient(app, follow_redirects=False)
    login_as(other, OTHER)

    assert fetch(other).status_code == 200


# ---- ticks and "Next I'm buying" -------------------------------------------------------------------------------------------------


def test_ticks_change_only_the_callers_games_and_report_the_pool(client, db, steam):
    fetch(client)
    crud.sync_wishlist(db, OTHER, [WishlistEntry(10, 0, when(1))], [StoreItem(10, "Half-Life", 999)], cap=1000)

    response = client.post("/wishlist/ticks", json={"untick": [10, 999]})

    assert response.json() == {"updated": 1, "pick_pool": 1}
    assert {g["appid"]: g["ticked"] for g in listed(client)["games"]} == {10: False, 20: True}
    assert db.scalar(select(WishlistGame.included_in_pick).where(WishlistGame.steamid == OTHER)) is True


def test_a_game_in_both_lists_is_unticked(client):
    fetch(client)
    response = client.post("/wishlist/ticks", json={"tick": [10], "untick": [10]})
    assert response.json() == {"updated": 1, "pick_pool": 1}
    assert {g["appid"]: g["ticked"] for g in listed(client)["games"]}[10] is False


def test_the_pick_is_one_of_the_ticked_games_only(client):
    fetch(client)
    client.post("/wishlist/ticks", json={"untick": [10]})

    picks = {client.post("/wishlist/pick").json()["appid"] for _ in range(10)}

    assert picks == {20}


def test_the_pick_carries_the_name_and_the_price(client):
    fetch(client)
    client.post("/wishlist/ticks", json={"untick": [20]})

    assert client.post("/wishlist/pick").json() == {"appid": 10, "name": "Half-Life", "price_usd_cents": 999, "price": "$9.99"}


def test_a_pick_with_nothing_fetched_says_empty_and_with_everything_unticked_says_none_ticked(client):
    response = client.post("/wishlist/pick")
    assert response.status_code == 404 and response.json()["detail"] == "wishlist_empty"

    fetch(client)
    client.post("/wishlist/ticks", json={"untick": [10, 20]})
    response = client.post("/wishlist/pick")
    assert response.status_code == 404 and response.json()["detail"] == "none_ticked"


# ---- "Bought" --------------------------------------------------------------------------------------------------------------------


def test_bought_when_the_library_now_has_the_game_removes_it_and_updates_the_library(client, db, steam):
    fetch(client)
    steam["library"] = [SteamGame(appid=10, name="Half-Life")]  # bought

    response = client.post("/wishlist/bought", json={"appid": 10})

    assert response.status_code == 200 and response.json() == {"bought": True, "hidden": 0, "skipped": None}
    assert [g["appid"] for g in listed(client)["games"]] == [20]
    assert crud.owns_game(db, ME, 10) and steam["library_calls"] == 1


def test_bought_when_the_game_is_not_in_the_library_yet_keeps_it_and_says_so(client, db, steam):
    fetch(client)

    response = client.post("/wishlist/bought", json={"appid": 10})

    assert response.status_code == 200 and response.json()["bought"] is False
    assert [g["appid"] for g in listed(client)["games"]] == [10, 20]
    assert steam["library_calls"] == 1


def test_bought_makes_no_call_to_steam_when_the_library_already_has_the_game(client, db, steam):
    fetch(client)
    crud.upsert_owned_games(db, ME, [SteamGame(appid=10, name="Half-Life")])

    response = client.post("/wishlist/bought", json={"appid": 10})

    assert response.json()["bought"] is True and steam["library_calls"] == 0
    assert [g["appid"] for g in listed(client)["games"]] == [20]


def test_a_hidden_library_game_still_counts_as_bought_and_is_not_un_hidden(client, db, steam):
    fetch(client)
    crud.upsert_owned_games(db, ME, [SteamGame(appid=10, name="Half-Life")])
    crud.set_hidden(db, ME, [10], True)

    response = client.post("/wishlist/bought", json={"appid": 10})

    assert response.json()["bought"] is True and steam["library_calls"] == 0
    assert db.get(UserGame, (ME, 10)).hidden is True  # type: ignore[union-attr]  # a sync never un-hides, and neither does this


def test_bought_uses_the_library_cooldown_and_keeps_the_game_when_it_has_to_wait(client, db, steam):
    fetch(client)
    crud.claim_sync(db, ME, settings.sync_cooldown_seconds)  # the library was fetched a moment ago, without the game

    response = client.post("/wishlist/bought", json={"appid": 10})

    assert response.status_code == 429 and response.json()["detail"] == "cooldown" and response.json()["retry_after"] > 0
    assert steam["library_calls"] == 0 and [g["appid"] for g in listed(client)["games"]] == [10, 20]


def test_bought_does_not_burn_the_library_cooldown_on_an_outage(client, steam):
    fetch(client)
    steam["library_error"] = SteamUnavailableError("HTTP 503")

    response = client.post("/wishlist/bought", json={"appid": 10})
    assert response.status_code == 503 and response.json()["detail"] == "steam_unavailable"

    steam["library_error"] = None
    assert client.post("/wishlist/bought", json={"appid": 10}).status_code == 200  # straight away


def test_bought_reports_what_the_library_merge_hid(client, db, steam):
    """The same merge as "Fetch my games", so a game Steam no longer lists is hidden and the answer says so."""
    fetch(client)
    crud.upsert_owned_games(db, ME, [SteamGame(appid=31, name="Gone")])
    steam["library"] = [SteamGame(appid=10, name="Half-Life")]

    response = client.post("/wishlist/bought", json={"appid": 10})

    assert response.json() == {"bought": True, "hidden": 1, "skipped": None}
    assert db.get(UserGame, (ME, 31)).hidden is True  # type: ignore[union-attr]


def test_a_game_that_is_not_on_the_wishlist_is_a_404_for_everybody(client, db, steam):
    fetch(client)
    crud.sync_wishlist(db, OTHER, [WishlistEntry(99, 0, when(5))], [StoreItem(99, "Theirs", 1)], cap=1000)

    for appid in (99, 12345):  # somebody else's game, and one that exists nowhere
        response = client.post("/wishlist/bought", json={"appid": appid})
        assert response.status_code == 404 and response.json()["detail"] == "not_found"
    assert steam["library_calls"] == 0 and crud.is_on_wishlist(db, OTHER, 99)


def test_a_busy_server_refuses_bought_without_claiming_the_library_cooldown(client, db, steam, monkeypatch):
    fetch(client)
    full = asyncio.Semaphore(1)
    asyncio.run(full.acquire())
    monkeypatch.setattr(wishlist, "_slots", full)

    response = client.post("/wishlist/bought", json={"appid": 10})

    assert response.status_code == 503 and response.json()["detail"] == "busy"
    assert db.scalar(select(User.last_synced_at).where(User.steamid == ME)) is None


# ---- hiding, once more over HTTP -------------------------------------------------------------------------------------------------


def test_hiding_and_unhiding_through_the_api_leaves_the_wishlist_as_it_was(client, db):
    crud.upsert_owned_games(db, ME, [SteamGame(appid=10, name="Half-Life")])
    fetch(client)
    client.post("/wishlist/ticks", json={"untick": [10]})
    before = listed(client)

    assert client.post("/games/hidden", json={"hide": [10]}).status_code == 200
    assert listed(client) == before
    assert client.post("/games/hidden", json={"unhide": [10]}).status_code == 200
    assert listed(client) == before


def test_deleting_the_account_takes_the_wishlist_with_it(client, db):
    fetch(client)
    crud.delete_user(db, ME)
    assert db.scalar(select(func.count()).select_from(WishlistGame).where(WishlistGame.steamid == ME)) == 0