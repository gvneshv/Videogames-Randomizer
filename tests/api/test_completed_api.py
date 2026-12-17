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
    assert response.json() == {"updated": 1, "pool_size": 2, "released": [], "kept": 0}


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
        assert client.post("/randomize").json()["name"] == "Game 30"

    client.post("/games/completed", json={"complete": [30]})
    response = client.post("/randomize")
    assert response.status_code == 404 and response.json()["detail"] == "none_included"


def test_a_garbage_body_is_refused(client):
    assert client.post("/games/completed", json={"complete": ["x"]}).status_code == 422


# ---- the list: completed games last, under a divider --------------------------------------------------------------------------------


def row_order(html):
    """The names in the library list, in page order, with the divider as '--'."""
    import re

    start = html.index('<ul id="library"')
    items = re.findall(r'<li[^>]*class="completed-divider"[^>]*>|<span class="game-name"[^>]*>(Game \d+)</span>', html[start : html.index("</ul>", start)])
    return ["--" if not name else name for name in items]


def test_without_completed_games_the_list_is_alphabetical_and_the_divider_is_hidden(client):
    html = client.get("/", headers=BROWSER).text

    assert row_order(html) == ["Game 10", "Game 20", "Game 30", "--"]
    assert '<li class="completed-divider" id="completed-divider" hidden>Completed</li>' in html


def test_completed_games_follow_the_divider_each_block_in_alphabetical_order(client):
    client.post("/games/completed", json={"complete": [30, 10]})

    html = client.get("/", headers=BROWSER).text

    assert row_order(html) == ["Game 20", "--", "Game 10", "Game 30"]
    assert '<li class="completed-divider" id="completed-divider">Completed</li>' in html


def test_every_row_carries_its_place_in_the_whole_alphabetical_list(client):
    client.post("/games/completed", json={"complete": [10]})

    html = client.get("/", headers=BROWSER).text

    # Game 10 sits last on the page, but its rank is still 0: the page uses it to put the row back when "Completed" is switched off.
    assert '<li class="completed" data-rank="0">' in html
    assert '<li data-rank="1">' in html and '<li data-rank="2">' in html


def test_a_completed_games_tick_is_saved_but_its_box_is_disabled(client):
    client.post("/games/completed", json={"complete": [10]})

    html = client.get("/", headers=BROWSER).text

    assert 'value="10" autocomplete="off" checked disabled>' in html  # the saved tick is kept
    assert 'value="20" autocomplete="off" checked>' in html  # a game in play stays editable
