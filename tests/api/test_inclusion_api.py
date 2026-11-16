"""HTTP-level tests for the library checklist (GET / and POST /games/inclusion).

Log in with the `login_as` fixture from conftest.py (no live Steam login needed).
"""

import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import crud
from app.db.session import Base, get_db
from app.main import app
from app.steam.client import Game as SteamGame


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def two_games(db):
    crud.get_or_create_user(db, "steam1")
    crud.upsert_owned_games(db, "steam1", [SteamGame(appid=10, name="Half-Life"), SteamGame(appid=20, name="Portal")])


def test_inclusion_requires_login(client):
    response = client.post("/games/inclusion", json={"exclude": [10]})
    assert response.status_code == 401


def test_inclusion_applies_batch_and_reports_pool_size(client, two_games, login_as):
    login_as(client, "steam1")

    response = client.post("/games/inclusion", json={"exclude": [10, 20]})
    assert response.status_code == 200
    assert response.json() == {"updated": 2, "pool_size": 0}

    response = client.post("/games/inclusion", json={"include": [20]})
    assert response.json() == {"updated": 1, "pool_size": 1}


def test_inclusion_rejects_non_integer_ids(client, two_games, login_as):
    login_as(client, "steam1")
    response = client.post("/games/inclusion", json={"exclude": ["not-an-id"]})
    assert response.status_code == 422


def test_index_renders_checkbox_state_from_the_database(client, two_games, login_as):
    login_as(client, "steam1")
    client.post("/games/inclusion", json={"exclude": [20]})

    html = client.get("/").text
    inputs = {m.group(1): m.group(0) for m in re.finditer(r'<input type="checkbox" value="(\d+)"[^>]*>', html)}

    assert "checked" in inputs["10"]
    assert "checked" not in inputs["20"]


def test_randomize_with_everything_unticked_still_shows_the_library(client, two_games, login_as):
    login_as(client, "steam1")
    client.post("/games/inclusion", json={"exclude": [10, 20]})

    html = client.post("/randomize").text

    assert "Every game is unticked" in html
    assert 'id="library"' in html  # the user can fix it without leaving the page


def test_index_greets_the_user_by_display_name_and_falls_back_to_steamid(client, two_games, db, login_as):
    login_as(client, "steam1")
    assert "SteamID steam1" in client.get("/").text  # no name stored yet

    crud.set_persona_name(db, "steam1", "<b>Alex</b>")
    html = client.get("/").text

    assert "Logged in as <strong>&lt;b&gt;Alex&lt;/b&gt;</strong>" in html  # escaped, never injected as markup


def test_library_panel_has_a_live_selected_counter_and_a_plain_apply_button(client, two_games, login_as):
    login_as(client, "steam1")

    html = client.get("/").text

    assert 'id="selected-count"' in html
    assert 'data-selected-format="{selected} of {total} selected"' in html
    assert re.search(r'<button[^>]*id="apply-btn"[^>]*>\s*Apply\s*</button>', html)  # no number baked into the button


def test_library_page_has_the_unapplied_changes_dialog(client, two_games, login_as):
    login_as(client, "steam1")

    html = client.get("/").text

    assert '<dialog id="unsaved-dialog"' in html
    assert "Changes not applied" in html
    assert 'id="unsaved-ok">Got it</button>' in html