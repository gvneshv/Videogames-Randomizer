"""Hidden games over HTTP: the Hide button's endpoint, the settings pop-up and its Unhide form, and what "Fetch my games" says when it hides (or refuses to)."""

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
    monkeypatch.setattr(settings, "sync_cooldown_seconds", 0)  # these tests fetch more than once
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def steam(monkeypatch):
    """Stub Steam: set `state["games"]` to what the next fetch returns."""
    state = {"games": [SteamGame(appid=n, name=f"Game {n}") for n in (10, 20, 30)]}

    async def fake_owned(steamid, api_key):
        return state["games"]

    async def no_wishlist(steamid, api_key):
        return []  # "Fetch my games" fetches the wishlist too: an empty one, here

    async def no_items(appids):
        return []

    async def no_name(steamid, api_key):
        return None

    monkeypatch.setattr("app.routers.library.get_owned_games", fake_owned)
    monkeypatch.setattr("app.routers.library.get_wishlist", no_wishlist)
    monkeypatch.setattr("app.routers.library.get_store_items", no_items)
    monkeypatch.setattr("app.routers.common.get_persona_name", no_name)
    return state


@pytest.fixture
def client(db, steam, login_as):
    crud.get_or_create_user(db, ME)
    crud.upsert_owned_games(db, ME, steam["games"])
    app.dependency_overrides[get_db] = lambda: db
    c = TestClient(app, follow_redirects=False)
    login_as(c, ME)
    yield c
    app.dependency_overrides.clear()


def test_hide_requires_login(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        assert TestClient(app).post("/games/hidden", json={"hide": [10]}).status_code == 401
    finally:
        app.dependency_overrides.clear()


def test_hide_removes_the_game_and_reports_the_new_counts(client, db):
    response = client.post("/games/hidden", json={"hide": [10]})

    assert response.status_code == 200
    assert response.json() == {"updated": 1, "pool_size": 2, "library_size": 2, "broken": 0}
    assert [g.appid for g in crud.get_hidden_games(db, ME)] == [10]


def test_the_main_page_no_longer_lists_a_hidden_game_but_keeps_its_hide_buttons_for_the_rest(client):
    client.post("/games/hidden", json={"hide": [10]})

    html = client.get("/", headers=BROWSER).text

    assert "Game 10" not in html
    assert 'data-hide-appid="20"' in html and 'data-hide-appid="10"' not in html


def test_unhide_through_the_json_endpoint_brings_it_back(client, db):
    client.post("/games/hidden", json={"hide": [10, 20]})

    response = client.post("/games/hidden", json={"unhide": [10]})

    assert response.json()["library_size"] == 2
    assert [g.appid for g in crud.get_hidden_games(db, ME)] == [20]


def test_hiding_a_game_that_is_not_yours_changes_nothing(client, db):
    crud.get_or_create_user(db, "76561198000000002")
    crud.upsert_owned_games(db, "76561198000000002", [SteamGame(appid=99, name="Theirs")])

    assert client.post("/games/hidden", json={"hide": [99]}).json()["updated"] == 0
    assert crud.get_hidden_games(db, "76561198000000002") == []


def test_a_garbage_body_is_refused(client):
    assert client.post("/games/hidden", json={"hide": ["x"]}).status_code == 422


def test_settings_lists_the_hidden_games_with_an_unhide_button_each(client):
    client.post("/games/hidden", json={"hide": [10, 20]})

    html = client.get("/settings", headers=BROWSER).text

    assert "Hidden games (2)" in html
    assert "Game 10" in html and "Game 20" in html and "Game 30" not in html.split('id="hidden-dialog"')[1].split("</dialog>")[0]
    assert html.count('action="/settings/hidden/unhide"') == 3  # one per game and "Unhide all"


def test_settings_with_nothing_hidden_says_so_and_offers_no_unhide_all(client):
    html = client.get("/settings", headers=BROWSER).text

    assert "No hidden games." in html and "Hidden games (0)" in html
    assert 'name="all"' not in html


def test_unhide_one_returns_to_the_open_list(client, db):
    client.post("/games/hidden", json={"hide": [10, 20]})

    response = client.post("/settings/hidden/unhide", data={"appid": "10"})

    assert (response.status_code, response.headers["location"]) == (303, "/settings#hidden")
    assert [g.appid for g in crud.get_hidden_games(db, ME)] == [20]


def test_unhide_all(client, db):
    client.post("/games/hidden", json={"hide": [10, 20]})

    client.post("/settings/hidden/unhide", data={"all": "1"})

    assert crud.get_hidden_games(db, ME) == []


@pytest.mark.parametrize("data", [{}, {"appid": "abc"}, {"appid": "-5"}, {"all": "0"}])
def test_unhide_ignores_anything_that_is_not_a_number_or_all(client, db, data):
    client.post("/games/hidden", json={"hide": [10]})

    response = client.post("/settings/hidden/unhide", data=data)

    assert response.status_code == 303
    assert len(crud.get_hidden_games(db, ME)) == 1


def test_unhide_requires_login(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        response = TestClient(app, follow_redirects=False).post("/settings/hidden/unhide", data={"all": "1"})
        assert response.headers["location"] == "/"
    finally:
        app.dependency_overrides.clear()


# ---- what "Fetch my games" says --------------------------------------------------------------------------------------------------------


def test_a_fetch_that_hides_says_how_many(client, steam):
    steam["games"] = steam["games"][:2]

    assert client.post("/games/refresh").headers["location"] == "/?notice=sync_hid&count=1"
    html = client.get("/?notice=sync_hid&count=1", headers=BROWSER).text
    assert "1 game is no longer in your Steam library" in html and "Hidden games" in html


def test_a_fetch_that_loses_the_locked_game_breaks_the_promise_and_says_so(client, steam, db):
    client.post("/games/30/lock")
    steam["games"] = steam["games"][:2]  # Steam no longer lists game 30

    assert client.post("/games/refresh").headers["location"] == "/?notice=sync_hid&count=1&broken=1"
    assert crud.get_promises(db, ME) == (0, 1) and crud.get_locked_games(db, ME) == []


def test_the_message_for_several_games_is_plural(client):
    assert "2 games are no longer" in client.get("/?notice=sync_hid&count=2", headers=BROWSER).text


def test_an_empty_steam_answer_gets_its_own_message_and_hides_nothing(client, steam, db):
    steam["games"] = []

    assert client.post("/games/refresh").headers["location"] == "/?notice=sync_empty"
    assert crud.get_hidden_games(db, ME) == []
    assert "Steam returned an empty library" in client.get("/?notice=sync_empty", headers=BROWSER).text


def test_a_refused_hide_says_so(client, steam, db, monkeypatch):
    monkeypatch.setattr(settings, "sync_hide_free_allowance", 0)
    monkeypatch.setattr(settings, "sync_hide_max_share", 0.1)
    steam["games"] = steam["games"][:1]  # 2 of 3 gone, over 10 %

    assert client.post("/games/refresh").headers["location"] == "/?notice=sync_threshold"
    assert crud.get_hidden_games(db, ME) == []
    assert "none were hidden" in client.get("/?notice=sync_threshold", headers=BROWSER).text


def test_a_garbage_count_is_shown_as_a_number_or_not_at_all(client):
    html = client.get("/?notice=sync_hid&count=<b>x</b>", headers=BROWSER).text

    assert "<b>x</b>" not in html