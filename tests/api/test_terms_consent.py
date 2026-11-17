"""The terms-and-privacy checkbox at sign-in (templates/index.html, routers/auth.py) and `users.terms_accepted_at`."""

import base64
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import crud
from app.db.models import User
from app.db.session import Base, get_db
from app.main import app
from app.routers.auth import CALLBACK_PATH
from tests.helpers import LOGIN_STEAMID, callback_params

BROWSER = {"accept": "text/html"}
FORM = {"content-type": "application/x-www-form-urlencoded"}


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
def client(db, monkeypatch):
    app.dependency_overrides[get_db] = lambda: db

    async def steam_says_valid(self, url, **kwargs):
        return httpx.Response(200, text="ns:http://specs.openid.net/auth/2.0\nis_valid:true\n", request=httpx.Request("POST", url))

    async def no_name(steamid, api_key):
        return None

    monkeypatch.setattr(httpx.AsyncClient, "post", steam_says_valid)
    monkeypatch.setattr("app.routers.common.get_persona_name", no_name)
    yield TestClient(app, follow_redirects=False)
    app.dependency_overrides.clear()


def session_of(response) -> dict:
    return json.loads(base64.b64decode(response.cookies["session"].split(".")[0]))


# --- the form -----------------------------------------------------------------------------------------------------------------------


def test_the_main_page_asks_for_the_box_before_the_button(client):
    html = client.get("/", headers=BROWSER).text

    assert 'action="/auth/steam/login" method="post"' in html
    box = html.index('name="accept"')
    assert 'required' in html[box - 40 : box + 60] and box < html.index("Sign in through Steam")
    assert 'href="/tos" target="_blank"' in html and 'href="/privacy" target="_blank"' in html


def test_there_is_no_plain_link_that_skips_the_box(client):
    assert 'href="/auth/steam/login"' not in client.get("/", headers=BROWSER).text
    assert client.get("/auth/steam/login").status_code == 405


# --- starting the sign-in -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("body", ["", "accept=0", "accept=", "accept=yes", "other=1"])
def test_without_the_box_nobody_is_sent_to_steam(client, body):
    response = client.post("/auth/steam/login", content=body, headers=FORM)

    assert response.status_code == 303 and response.headers["location"] == "/?notice=terms_required"
    assert "terms_accepted" not in (session_of(response) if "session" in response.cookies else {})


def test_with_the_box_the_browser_goes_to_steam_and_the_acceptance_is_remembered(client):
    response = client.post("/auth/steam/login", data={"accept": "1"})

    assert response.status_code == 303 and response.headers["location"].startswith("https://steamcommunity.com/openid/login")
    assert session_of(response) == {"terms_accepted": True}


def test_a_browser_that_ticked_the_box_may_try_again_without_ticking_again(client):
    client.post("/auth/steam/login", data={"accept": "1"})  # then Steam did not answer: the outage page's "Try again" button

    again = client.post("/auth/steam/login")

    assert again.headers["location"].startswith("https://steamcommunity.com/")


def test_the_refusal_is_explained_on_the_main_page(client):
    html = client.get("/?notice=terms_required", headers=BROWSER).text

    assert 'id="terms-required-dialog"' in html and "tick the box" in html


# --- the callback -------------------------------------------------------------------------------------------------------------------


def test_a_callback_that_never_passed_the_form_is_refused_before_steam_is_asked(client, db, monkeypatch):
    async def must_not_be_called(*args, **kwargs):
        raise AssertionError("Steam was asked about a sign-in that never ticked the box")

    monkeypatch.setattr("app.routers.auth.verify_login_callback", must_not_be_called)

    response = client.get(CALLBACK_PATH, params=callback_params())

    assert response.headers["location"] == "/?notice=terms_required"
    assert db.get(User, LOGIN_STEAMID) is None


def test_the_first_acceptance_is_stored_with_the_new_account(client, db):
    client.post("/auth/steam/login", data={"accept": "1"})

    response = client.get(CALLBACK_PATH, params=callback_params())

    assert response.headers["location"] == "/"
    user = db.get(User, LOGIN_STEAMID)
    assert user is not None and user.terms_accepted_at is not None


def test_a_later_sign_in_keeps_the_first_time_but_still_needs_the_box(client, db):
    client.post("/auth/steam/login", data={"accept": "1"})
    client.get(CALLBACK_PATH, params=callback_params())
    first = db.get(User, LOGIN_STEAMID).terms_accepted_at
    client.post("/logout")

    refused = client.get(CALLBACK_PATH, params=callback_params())  # a logout empties the session: the box has to be ticked again
    assert refused.headers["location"] == "/?notice=terms_required"

    client.post("/auth/steam/login", data={"accept": "1"})
    client.get(CALLBACK_PATH, params=callback_params())
    db.expire_all()
    assert db.get(User, LOGIN_STEAMID).terms_accepted_at == first


def test_an_account_from_before_the_box_gets_its_time_at_the_next_sign_in(client, db):
    crud.get_or_create_user(db, LOGIN_STEAMID)
    assert db.get(User, LOGIN_STEAMID).terms_accepted_at is None
    client.post("/auth/steam/login", data={"accept": "1"})

    client.get(CALLBACK_PATH, params=callback_params())

    db.expire_all()
    assert db.get(User, LOGIN_STEAMID).terms_accepted_at is not None


# --- crud ---------------------------------------------------------------------------------------------------------------------------


def test_the_time_only_fills_an_empty_value_and_never_creates_a_user(db):
    import datetime

    crud.get_or_create_user(db, LOGIN_STEAMID)
    first, later = datetime.datetime(2026, 1, 1), datetime.datetime(2026, 6, 1)

    assert crud.record_terms_acceptance(db, LOGIN_STEAMID, first) is True
    assert crud.record_terms_acceptance(db, LOGIN_STEAMID, later) is False
    db.expire_all()
    assert db.get(User, LOGIN_STEAMID).terms_accepted_at == first
    assert crud.record_terms_acceptance(db, "999", first) is False and db.get(User, "999") is None


def test_the_export_carries_the_time(db):
    import datetime

    from app.account.data_export import collect

    crud.get_or_create_user(db, LOGIN_STEAMID)
    crud.record_terms_acceptance(db, LOGIN_STEAMID, datetime.datetime(2026, 2, 3, 4, 5, 6))

    exported = collect(db, LOGIN_STEAMID)
    assert exported is not None and str(exported["account"]["terms_accepted_at"]).startswith("2026-02-03T04:05:06")
