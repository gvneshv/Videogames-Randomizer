"""The wishlist endpoints over HTTP: login, ticks, "Next I'm buying" and "Bought".

The wishlist is filled by "Fetch my games" (tests/api/test_sync_api.py has that, with every Steam failure).
Here `fetch(client)` stores what the stubbed Steam lists straight into the database,
so these tests start from a fetched wishlist without going through the library's fetch and its cooldown.
Steam is replaced by a stub (`app.routers.wishlist.get_owned_games`, which "Bought" uses), so these never touch the network.
"""

import asyncio
import datetime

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
from app.steam.client import SteamUnavailableError, StoreItem, WishlistEntry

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

    monkeypatch.setattr("app.routers.wishlist.get_owned_games", fake_library)
    state["fake_wishlist"], state["fake_items"] = fake_wishlist, fake_items
    return state


@pytest.fixture
def client(db, steam, login_as):
    for steamid in (ME, OTHER):
        crud.get_or_create_user(db, steamid)
    app.dependency_overrides[get_db] = lambda: db
    c = TestClient(app, follow_redirects=False)
    c.db, c.steam = db, steam  # type: ignore[attr-defined]  # for fetch() and listed() below
    login_as(c, ME)
    yield c
    app.dependency_overrides.clear()


def fetch(client) -> None:
    """What a successful "Fetch my games" leaves for the wishlist: what the stub lists, stored the way the fetch stores it."""
    steam = client.steam
    entries = steam["wishlist"]
    items = [steam["items"][entry.appid] for entry in entries if entry.appid in steam["items"]]
    crud.sync_wishlist(client.db, ME, entries, items, cap=settings.max_wishlist_per_user)


def listed(client) -> dict:
    """The stored wishlist as the person's panel lists it, for comparing before and after."""
    games = crud.get_wishlist_games(client.db, ME)
    return {
        "fetched_at": crud.get_wishlist_fetched_at(client.db, ME),
        "games": [{"appid": g.appid, "name": g.name, "ticked": g.included_in_pick, "price_usd_cents": g.price_usd_cents} for g in games],
    }


# ---- login -----------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("post", "/wishlist/ticks", {"tick": [1]}),
        ("post", "/wishlist/pick", None),
        ("post", "/wishlist/bought", {"appid": 1}),
        ("post", "/wishlist/prices", None),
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


def test_a_wishlist_pick_earns_the_same_first_pick_badge_as_a_library_pick_and_an_empty_one_does_not(client):
    assert client.post("/wishlist/pick").status_code == 404
    assert "first_pick" not in [item["key"] for item in client.get("/achievements").json()["achievements"]]
    fetch(client)

    assert client.post("/wishlist/pick").status_code == 200

    assert "first_pick" in [item["key"] for item in client.get("/achievements").json()["achievements"]]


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


def test_the_panel_shows_a_running_sale_as_a_percent_with_the_regular_price_in_its_title(client):
    future = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) + datetime.timedelta(days=3)
    client.steam["items"][10] = StoreItem(10, "Half-Life", 749, 1499, 50, future)
    fetch(client)

    html = client.get("/").text

    ends = f"{future.day} {future:%b %Y}"
    assert f'<span class="wishlist-sale" title="Regular price $14.99, sale ends {ends}" data-original="$14.99" data-ends="{ends}">-50%</span>' in html
    assert '<span class="wishlist-price on-sale">$7.49</span>' in html  # the sale price is marked so that CSS can colour it
    assert html.count('class="wishlist-sale"') == 1  # the other game has no sale


def test_a_sale_that_ended_since_the_fetch_shows_the_regular_price_and_no_badge(client):
    past = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) - datetime.timedelta(hours=1)
    client.steam["items"][10] = StoreItem(10, "Half-Life", 749, 1499, 50, past)
    fetch(client)

    html = client.get("/").text

    assert '<span class="wishlist-price">$14.99</span>' in html
    assert "wishlist-sale" not in html.replace(".wishlist-sale", "")  # no badge element in the page


def test_the_pick_names_the_price_that_is_true_now(client):
    past = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) - datetime.timedelta(minutes=1)
    client.steam["items"][10] = StoreItem(10, "Half-Life", 749, 1499, 50, past)
    client.steam["wishlist"] = [WishlistEntry(10, 0, when(1))]
    fetch(client)

    assert client.post("/wishlist/pick").json() == {"appid": 10, "name": "Half-Life", "price_usd_cents": 749, "price": "$14.99"}


def test_a_sale_without_an_end_date_still_shows_but_names_no_end(client):
    client.steam["items"][10] = StoreItem(10, "Half-Life", 749, 1499, 50, None)
    fetch(client)

    html = client.get("/").text

    assert '<span class="wishlist-sale" title="Regular price $14.99" data-original="$14.99" data-ends="">-50%</span>' in html
