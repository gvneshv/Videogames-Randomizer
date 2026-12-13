"""Prices that have grown old: the refresh the page asks for after it has rendered (POST /wishlist/prices).

What is pinned: who is asked about (only old prices, only your own wishlist), that reloading costs Steam nothing, that a failure changes nothing and can be retried,
and that the page asks only when it has something old to show.
Steam is a stub, as in test_wishlist_api.py, whose fixtures are used here.
"""

import asyncio
import datetime
from pathlib import Path

from sqlalchemy import update

from app.db import crud
from app.db.models import Game, User
from app.routers import wishlist
from app.steam.client import SteamUnavailableError, StoreItem, WishlistEntry
from app.steam.pricing import PRICE_MAX_AGE, is_stale
from tests.api.test_wishlist_api import ME, OTHER, client, db, fetch, steam, when  # noqa: F401  (pytest fixtures)

STATIC = Path(__file__).resolve().parents[2] / "app" / "static"


def stub_store(client, monkeypatch) -> None:
    monkeypatch.setattr("app.routers.wishlist.get_store_items", client.steam["fake_items"])


def age(db, appid: int, by: datetime.timedelta) -> datetime.datetime:
    moment = crud.utcnow() - by
    db.execute(update(Game).where(Game.appid == appid).values(price_fetched_at=moment))
    db.commit()
    db.expire_all()
    return moment


def stamp(db, appid: int) -> datetime.datetime | None:
    db.expire_all()
    return db.get(Game, appid).price_fetched_at


OLD = PRICE_MAX_AGE + datetime.timedelta(minutes=1)
RECENT = PRICE_MAX_AGE - datetime.timedelta(minutes=1)


def test_the_age_rule():
    now = datetime.datetime(2026, 5, 1, 12)
    assert PRICE_MAX_AGE == datetime.timedelta(hours=6)
    assert is_stale(None, now) and is_stale(now - PRICE_MAX_AGE, now)
    assert not is_stale(now - PRICE_MAX_AGE + datetime.timedelta(seconds=1), now)


def test_the_database_claim_follows_the_same_rule_as_is_stale(client, db):
    fetch(client)
    now = datetime.datetime(2026, 5, 1, 12)
    db.execute(update(Game).where(Game.appid == 10).values(price_fetched_at=now - PRICE_MAX_AGE))
    db.execute(update(Game).where(Game.appid == 20).values(price_fetched_at=now - PRICE_MAX_AGE + datetime.timedelta(seconds=1)))
    db.commit()

    assert set(crud.claim_stale_prices(db, ME, now).previous) == {10}


def test_only_old_prices_are_asked_about_and_the_rows_answer_with_the_new_sale(client, db, monkeypatch):
    fetch(client)
    stub_store(client, monkeypatch)
    age(db, 10, OLD)
    kept = age(db, 20, RECENT)
    client.steam["items"][10] = StoreItem(10, "Half-Life", 499, price_original_usd_cents=999, price_discount_pct=50)

    response = client.post("/wishlist/prices")

    assert response.status_code == 200
    assert client.steam["items_calls"] == [[10]]
    rows = {row["appid"]: row for row in response.json()["games"]}
    assert set(rows) == {10, 20}  # every row, so that a tab that lost a race still gets what is stored
    assert (rows[10]["price"], rows[10]["sale"], rows[10]["sale_original"], rows[10]["cents"], rows[10]["off"]) == ("$4.99", "-50%", "$9.99", 499, 50)
    assert rows[20]["price"] is None and rows[20]["sale"] is None
    assert stamp(db, 20) == kept


def test_reloading_asks_steam_once(client, db, monkeypatch):
    fetch(client)
    stub_store(client, monkeypatch)
    age(db, 10, OLD)
    age(db, 20, OLD)

    assert client.post("/wishlist/prices").status_code == 200
    assert client.post("/wishlist/prices").status_code == 200

    assert len(client.steam["items_calls"]) == 1


def test_a_game_steam_does_not_answer_for_keeps_its_price_and_is_not_asked_again_at_once(client, db, monkeypatch):
    fetch(client)
    stub_store(client, monkeypatch)
    age(db, 10, OLD)
    del client.steam["items"][10]

    client.post("/wishlist/prices")
    client.post("/wishlist/prices")

    assert client.steam["items_calls"] == [[10]]
    db.expire_all()
    assert db.get(Game, 10).price_usd_cents == 999


def test_a_refresh_never_uses_the_fetch_my_games_cooldown(client, db, monkeypatch):
    fetch(client)
    stub_store(client, monkeypatch)
    age(db, 10, OLD)

    client.post("/wishlist/prices")

    db.expire_all()
    assert db.get(User, ME).last_synced_at is None


def test_only_your_own_wishlist_is_refreshed(client, db, monkeypatch):
    fetch(client)
    crud.sync_wishlist(db, OTHER, [WishlistEntry(77, 0, when(1))], [StoreItem(77, "Theirs", 100)], cap=10)
    stub_store(client, monkeypatch)
    theirs = age(db, 77, OLD)
    age(db, 10, OLD)

    response = client.post("/wishlist/prices")

    assert client.steam["items_calls"] == [[10]]
    assert 77 not in {row["appid"] for row in response.json()["games"]}
    assert stamp(db, 77) == theirs


def test_an_outage_changes_nothing_and_the_next_page_load_tries_again(client, db, monkeypatch):
    fetch(client)
    stub_store(client, monkeypatch)
    before = age(db, 10, OLD)
    client.steam["items_error"] = SteamUnavailableError("down")

    response = client.post("/wishlist/prices")

    assert response.status_code == 503 and response.json()["detail"] == "steam_unavailable"
    assert stamp(db, 10) == before
    client.steam["items_error"] = None
    assert client.post("/wishlist/prices").status_code == 200
    assert client.steam["items_calls"] == [[10], [10]]


def test_an_unexpected_error_releases_the_games_too(client, db, monkeypatch):
    fetch(client)
    stub_store(client, monkeypatch)
    before = age(db, 10, OLD)
    client.steam["items_error"] = RuntimeError("a bug")

    try:
        client.post("/wishlist/prices")
    except RuntimeError:
        pass

    assert stamp(db, 10) == before


def test_releasing_a_claim_leaves_newer_prices_alone(client, db):
    fetch(client)
    age(db, 10, OLD)
    claim = crud.claim_stale_prices(db, ME)
    newer = age(db, 10, datetime.timedelta(seconds=-5))  # a "Fetch my games" that ran while we waited

    crud.release_price_claim(db, claim)

    assert stamp(db, 10) == newer


def test_a_busy_server_refuses_without_claiming_anything(client, db, monkeypatch):
    fetch(client)
    stub_store(client, monkeypatch)
    before = age(db, 10, OLD)
    monkeypatch.setattr(wishlist, "_price_slots", asyncio.Semaphore(0))

    response = client.post("/wishlist/prices")

    assert response.status_code == 503 and response.json()["detail"] == "busy"
    assert stamp(db, 10) == before and client.steam["items_calls"] == []


def test_the_page_asks_only_when_it_shows_an_old_price(client, db):
    assert "data-prices-stale" not in client.get("/").text  # nothing fetched
    fetch(client)
    assert "data-prices-stale" not in client.get("/").text  # just fetched
    age(db, 20, OLD)
    assert "data-prices-stale" in client.get("/").text


def test_the_script_asks_once_and_redraws_the_rows_in_place(client):
    script = (STATIC / "js" / "wishlist.js").read_text(encoding="utf-8")
    assert "if (list.dataset.pricesStale !== undefined) {\n    refreshPrices();" in script.replace("\r\n", "\n")
    assert 'call("POST", "/wishlist/prices")' in script
    assert 'element.className = "wishlist-" + kind;' in script
    assert '<template id="wishlist-part-template"><span></span></template>' in client.get("/").text


def test_a_game_somebody_else_took_between_the_look_and_the_stamp_is_not_claimed_twice(client, db, monkeypatch):
    """Two page loads at once: the age check has to be part of the UPDATE, not only of the SELECT before it."""
    fetch(client)
    age(db, 10, OLD)
    real_chunks = crud._chunks

    def another_request_wins_first(items, size):
        db.execute(update(Game).where(Game.appid == 10).values(price_fetched_at=crud.utcnow()))
        return real_chunks(items, size)

    monkeypatch.setattr(crud, "_chunks", another_request_wins_first)

    assert crud.claim_stale_prices(db, ME).previous == {}
