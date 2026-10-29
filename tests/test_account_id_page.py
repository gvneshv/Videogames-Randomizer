"""The account ID on the page: who sees it, how it is marked up, and what happens when it cannot be shown (templates/index.html, js/account-id.js)."""

import logging
import re

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.db import crud
from app.db.session import Base, get_db
from app.main import app

BROWSER = {"accept": "text/html"}
ID_PATTERN = re.compile(r"\b[A-Z2-9]{5}(?:-[A-Z2-9]{5}){3}\b")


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


def _member(db, client, login_as, steamid):
    crud.get_or_create_user(db, steamid)
    crud.ensure_account_id(db, steamid)
    login_as(client, steamid)


def test_the_owner_sees_their_own_id_as_a_copy_button(db, client, login_as):
    _member(db, client, login_as, "1")
    mine = crud.get_account_id(db, "1")

    html = client.get("/", headers=BROWSER).text

    assert f'id="account-id"' in html and f">{mine}</button>" in html
    assert 'data-copied="Copied!"' in html and "data-copy-failed=" in html
    assert '<span id="account-id-flash" class="account-id-flash" aria-hidden="true"></span>' in html  # the visible flash is decoration...
    assert 'id="account-id-status"' in html and 'role="status"' in html  # ...what a screen reader hears is this live region
    assert "Keep it private." in html
    assert '<script src="/static/js/account-id.js" defer></script>' in html


def test_only_the_owners_id_is_on_the_page(db, client, login_as):
    _member(db, client, login_as, "2")  # somebody else exists
    other = crud.get_account_id(db, "2")
    _member(db, client, login_as, "1")
    mine = crud.get_account_id(db, "1")

    html = client.get("/", headers=BROWSER).text

    assert ID_PATTERN.findall(html) == [mine]
    assert other not in html


def test_the_stored_token_never_reaches_the_page(db, client, login_as):
    _member(db, client, login_as, "1")
    token = db.execute(text("SELECT account_id_encrypted FROM users")).scalar_one()

    assert token not in client.get("/", headers=BROWSER).text


def test_a_visitor_who_is_not_signed_in_sees_no_id_and_loads_no_script(db, client):
    crud.get_or_create_user(db, "1")
    crud.ensure_account_id(db, "1")

    html = client.get("/", headers=BROWSER).text

    assert ID_PATTERN.findall(html) == []
    assert "account-id" not in html


def test_a_cookie_that_predates_account_ids_still_gets_one_on_the_first_visit(db, client, login_as):
    crud.get_or_create_user(db, "1")  # the account exists, the ID was never issued
    login_as(client, "1")
    assert crud.get_account_id(db, "1") is None

    html = client.get("/", headers=BROWSER).text

    issued = crud.get_account_id(db, "1")
    assert issued is not None and f">{issued}</button>" in html


def test_the_id_stays_the_same_across_visits(db, client, login_as):
    _member(db, client, login_as, "1")
    first = ID_PATTERN.findall(client.get("/", headers=BROWSER).text)
    second = ID_PATTERN.findall(client.get("/", headers=BROWSER).text)
    assert len(first) == 1 and first == second


def test_the_page_with_the_id_is_never_cached(db, client, login_as):
    _member(db, client, login_as, "1")
    assert client.get("/", headers=BROWSER).headers["cache-control"] == "no-store"


def test_the_page_without_the_id_is_left_alone(client):
    assert "cache-control" not in client.get("/", headers=BROWSER).headers


def test_the_page_that_explains_an_empty_pool_shows_it_too_and_is_not_cached(db, client, login_as):
    """POST /randomize renders the same template when there is nothing to pick from."""
    _member(db, client, login_as, "1")

    response = client.post("/randomize")

    assert ID_PATTERN.findall(response.text) != []
    assert response.headers["cache-control"] == "no-store"


def test_a_key_that_cannot_read_the_ids_does_not_break_the_page(db, client, login_as, monkeypatch, caplog):
    _member(db, client, login_as, "1")
    mine = crud.get_account_id(db, "1")
    monkeypatch.setattr(settings, "user_id_encryption_key", Fernet.generate_key().decode())

    with caplog.at_level(logging.ERROR, logger="app.routers.pages"):
        response = client.get("/", headers=BROWSER)

    assert response.status_code == 200
    assert "Logged in as" in response.text and "account-id" not in response.text
    assert "USER_ID_ENCRYPTION_KEY" in caplog.text
    assert mine not in caplog.text and "1" not in [r.args for r in caplog.records]  # neither the ID nor the user ends up in the log


def test_the_copy_script_is_served_and_has_the_fallbacks(client):
    response = client.get("/static/js/account-id.js")

    assert response.status_code == 200
    for needle in ("navigator.clipboard", "execCommand", "dataset.copied", "dataset.copyFailed", "SHOW_MS = 2000", "is-copied"):
        assert needle in response.text


def test_the_main_title_uses_the_pixel_font_class_with_and_without_a_login(db, client, login_as):
    assert '<h1 class="brand-title">Videogames Randomizer</h1>' in client.get("/", headers=BROWSER).text
    _member(db, client, login_as, "1")
    assert '<h1 class="brand-title">Videogames Randomizer</h1>' in client.get("/", headers=BROWSER).text


def test_every_theme_sets_the_glow_and_the_light_one_turns_it_off(client):
    css = client.get("/static/css/themes.css").text
    assert css.count("--glow:") == 3
    assert re.search(r'\[data-theme="console"\] \{[^}]*--glow: 0%;', css)

