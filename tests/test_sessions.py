"""Login sessions: what a cookie must prove, how it is revoked, and the flags it is issued with.

A "device" in these tests is a separate TestClient (its own cookie jar) talking to the same database.
"""

import base64
import datetime
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.middleware.sessions import SessionMiddleware

from app.config import Settings, settings
from app.db import crud
from app.db.models import User
from app.db.session import Base, get_db
from app.main import app
from app.routers.auth import CALLBACK_PATH

BROWSER = {"accept": "text/html"}
STEAMID = "76561198000000000"
SIGNED_IN = "Logged in as"
SIGN_IN_BUTTON = 'class="steam-signin"'


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    crud.get_or_create_user(session, STEAMID)
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def device(db):
    """Make a new browser (own cookie jar) against the shared test database."""
    app.dependency_overrides[get_db] = lambda: db

    def make() -> TestClient:
        return TestClient(app, follow_redirects=False)

    yield make
    app.dependency_overrides.clear()


def forge_cookie(client: TestClient, payload: dict) -> None:
    """Put a correctly SIGNED cookie with an arbitrary payload in the jar: what a bug (not an attacker without the key) could produce."""
    data = base64.b64encode(json.dumps(payload).encode("utf-8"))
    client.cookies.set("session", TimestampSigner("test-secret").sign(data).decode("utf-8"))


def is_signed_in(client: TestClient) -> bool:
    html = client.get("/", headers=BROWSER).text
    assert (SIGNED_IN in html) != (SIGN_IN_BUTTON in html)  # exactly one of the two states is shown
    return SIGNED_IN in html


def set_cookie_headers(response) -> list[str]:
    return response.headers.get_list("set-cookie")


# ---- what a cookie must prove ---------------------------------------------------------------------------------------------------------


def test_a_cookie_with_the_current_version_is_a_login(device, login_as):
    client = device()
    login_as(client, STEAMID, version=0)

    assert is_signed_in(client)


def test_a_revoked_cookie_is_not_a_login_and_is_cleared(device, login_as, db):
    client = device()
    login_as(client, STEAMID, version=0)
    crud.bump_session_version(db, STEAMID)

    response = client.get("/", headers=BROWSER)

    assert SIGN_IN_BUTTON in response.text
    cleared = [h for h in set_cookie_headers(response) if h.startswith("session=null")]
    assert cleared and "1970" in cleared[0]  # the browser is told to drop it, so it stops sending a dead cookie


@pytest.mark.parametrize(
    "payload",
    [
        {"steamid": STEAMID},  # cookie from before session versions existed
        {"steamid": STEAMID, "sv": 5},  # claims a version the database never issued
        {"steamid": STEAMID, "sv": "0"},  # wrong type
        {"steamid": STEAMID, "sv": None},
        {"steamid": STEAMID, "sv": 0.0},
        {"steamid": STEAMID, "sv": False},  # JSON false == 0 in Python; must not pass for version 0
        {"sv": 0},  # no user at all
        {"steamid": 76561198000000000, "sv": 0},  # a number instead of a string
        {"steamid": ["x"], "sv": 0},
    ],
)
def test_a_cookie_that_does_not_exactly_match_is_not_a_login(device, payload):
    client = device()
    forge_cookie(client, payload)

    assert not is_signed_in(client)


def test_a_true_cannot_pass_for_version_one(device, db):
    crud.bump_session_version(db, STEAMID)  # version is now 1
    client = device()
    forge_cookie(client, {"steamid": STEAMID, "sv": True})

    assert not is_signed_in(client)


def test_a_valid_cookie_for_a_user_who_does_not_exist_is_not_a_login(device, login_as):
    client = device()
    login_as(client, "76561198999999999", version=0)

    assert not is_signed_in(client)


def test_a_stale_cookie_cannot_recreate_a_deleted_user(device, login_as, db, monkeypatch):
    """The old behavior: endpoints called get_or_create_user, so any still-signed cookie quietly brought a deleted account back."""

    async def must_not_be_called(steamid, api_key):
        raise AssertionError("Steam must not be called for someone who is not logged in")

    monkeypatch.setattr("app.routers.library.get_owned_games", must_not_be_called)
    client = device()
    login_as(client, STEAMID, version=0)
    db.delete(db.get(User, STEAMID))
    db.commit()

    response = client.post("/games/refresh")

    assert response.headers["location"] == "/"
    assert db.get(User, STEAMID) is None


def test_every_endpoint_refuses_a_revoked_cookie(device, login_as, db, monkeypatch):
    async def must_not_be_called(steamid, api_key):
        raise AssertionError("Steam must not be called for someone who is not logged in")

    monkeypatch.setattr("app.routers.library.get_owned_games", must_not_be_called)
    client = device()
    login_as(client, STEAMID, version=0)
    crud.bump_session_version(db, STEAMID)

    assert client.post("/games/inclusion", json={"include": [1]}).status_code == 401
    assert client.post("/games/refresh").headers["location"] == "/"
    assert SIGN_IN_BUTTON in client.post("/randomize", headers=BROWSER).text


# ---- logging out ---------------------------------------------------------------------------------------------------------------------


def test_logging_out_removes_this_browsers_cookie(device, login_as):
    client = device()
    login_as(client, STEAMID)

    response = client.post("/logout")

    assert response.status_code == 303 and response.headers["location"] == "/"
    assert any(h.startswith("session=null") for h in set_cookie_headers(response))


def test_plain_logout_does_not_revoke_a_copy_of_the_cookie(device, login_as):
    """The documented limit: 'Log out' only ends THIS browser. A copied cookie keeps working until it expires or 'all devices' is used."""
    browser, stolen_copy = device(), device()
    login_as(browser, STEAMID)
    login_as(stolen_copy, STEAMID)

    browser.post("/logout")

    assert is_signed_in(stolen_copy)


def test_logging_out_on_all_devices_ends_every_login_of_that_user(device, login_as, db):
    laptop, phone = device(), device()
    login_as(laptop, STEAMID)
    login_as(phone, STEAMID)

    response = laptop.post("/logout/all")

    assert response.status_code == 303 and response.headers["location"] == "/"
    assert crud.get_session_version(db, STEAMID) == 1
    assert not is_signed_in(laptop)
    assert not is_signed_in(phone)


def test_logging_out_everywhere_does_not_touch_other_users(device, login_as, db):
    other = "76561198000000001"
    crud.get_or_create_user(db, other)
    mine, theirs = device(), device()
    login_as(mine, STEAMID)
    login_as(theirs, other)

    mine.post("/logout/all")

    assert crud.get_session_version(db, other) == 0
    assert is_signed_in(theirs)


def test_logging_out_everywhere_while_logged_out_changes_nothing(device, db):
    client = device()

    response = client.post("/logout/all")

    assert response.headers["location"] == "/"
    assert crud.get_session_version(db, STEAMID) == 0


def test_a_revoked_cookie_cannot_bump_anything(device, login_as, db):
    """Someone holding an already-revoked cookie must not be able to push the version around (or sign the real owner out again)."""
    client = device()
    login_as(client, STEAMID, version=0)
    crud.bump_session_version(db, STEAMID)  # now at 1

    client.post("/logout/all")

    assert crud.get_session_version(db, STEAMID) == 1


@pytest.mark.parametrize("path", ["/logout", "/logout/all"])
def test_logging_out_is_not_available_through_a_link(device, login_as, path):
    """A GET that signs people out can be triggered by any page that embeds an image or a link."""
    client = device()
    login_as(client, STEAMID)

    assert client.get(path, headers=BROWSER).status_code in (404, 405)
    assert is_signed_in(client)


def test_the_page_offers_both_logouts_as_forms(device, login_as):
    client = device()
    login_as(client, STEAMID)

    html = client.get("/", headers=BROWSER).text

    assert '<form action="/logout" method="post"' in html
    assert '<form action="/logout/all" method="post"' in html
    assert 'href="/logout"' not in html


# ---- signing in ----------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def steam_says_valid(monkeypatch):
    async def fake_post(self, url, **kwargs):
        return httpx.Response(200, text="ns:http://specs.openid.net/auth/2.0\nis_valid:true\n", request=httpx.Request("POST", url))

    async def no_name(steamid, api_key):
        return None

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    monkeypatch.setattr("app.routers.common.get_persona_name", no_name)


def genuine_callback() -> dict:
    nonce = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") + "x"
    return {
        "openid.ns": "http://specs.openid.net/auth/2.0",
        "openid.mode": "id_res",
        "openid.claimed_id": f"https://steamcommunity.com/openid/id/{STEAMID}",
        "openid.identity": f"https://steamcommunity.com/openid/id/{STEAMID}",
        "openid.return_to": f"{settings.app_base_url}{CALLBACK_PATH}",
        "openid.response_nonce": nonce,
        "openid.assoc_handle": "1234567890",
        "openid.signed": "signed,op_endpoint,claimed_id,identity,return_to,response_nonce,assoc_handle",
        "openid.sig": "abc=",
    }


def test_signing_in_issues_a_cookie_that_carries_the_current_version(device, steam_says_valid, db):
    crud.bump_session_version(db, STEAMID)
    crud.bump_session_version(db, STEAMID)  # the user has signed out everywhere twice before
    client = device()

    response = client.get(CALLBACK_PATH, params=genuine_callback())

    assert response.status_code == 303
    assert is_signed_in(client)  # the cookie the callback set is accepted at version 2, not just at 0


def test_signing_in_after_logging_out_everywhere_works_again(device, steam_says_valid):
    client = device()
    client.get(CALLBACK_PATH, params=genuine_callback())
    client.post("/logout/all")
    assert not is_signed_in(client)

    client.get(CALLBACK_PATH, params=genuine_callback())

    assert is_signed_in(client)


def test_signing_in_creates_the_account_the_first_time(device, steam_says_valid, db):
    db.delete(db.get(User, STEAMID))
    db.commit()
    client = device()

    client.get(CALLBACK_PATH, params=genuine_callback())

    assert db.get(User, STEAMID) is not None
    assert is_signed_in(client)


def test_signing_in_issues_the_account_id_and_keeps_it_on_later_sign_ins(device, steam_says_valid, db):
    assert crud.get_account_id(db, STEAMID) is None  # an account from before IDs existed

    device().get(CALLBACK_PATH, params=genuine_callback())
    first = crud.get_account_id(db, STEAMID)
    device().get(CALLBACK_PATH, params=genuine_callback())

    assert first is not None
    assert crud.get_account_id(db, STEAMID) == first


def test_signing_in_replaces_whatever_the_session_held_before(device, steam_says_valid, db):
    other = "76561198000000001"
    crud.get_or_create_user(db, other)
    client = device()
    forge_cookie(client, {"steamid": other, "sv": 0, "leftover": "x"})

    client.get(CALLBACK_PATH, params=genuine_callback())
    html = client.get("/", headers=BROWSER).text

    assert f"SteamID {STEAMID}" in html and other not in html


# ---- cookie flags ---------------------------------------------------------------------------------------------------------------------


def session_cookie_header(client: TestClient) -> str:
    response = client.get("/", headers=BROWSER)
    headers = [h for h in set_cookie_headers(response) if h.startswith("session=") and not h.startswith("session=null")]
    assert headers, "an authenticated response should (re)issue the session cookie"
    return headers[0].lower()


def test_the_cookie_is_http_only_lax_and_lives_for_the_configured_time(device, login_as):
    client = device()
    login_as(client, STEAMID)

    header = session_cookie_header(client)

    assert "httponly" in header
    assert "samesite=lax" in header
    assert f"max-age={settings.session_max_age_seconds}" in header
    assert settings.session_max_age_seconds == 30 * 24 * 60 * 60


def test_the_cookie_is_reissued_on_every_response_so_the_limit_is_inactivity(device, login_as):
    """Pinned because it is how 30 days behaves: a person who visits at least monthly never has to sign in again.
    If a Starlette upgrade stops re-issuing it, this fails and the docs must change."""
    client = device()
    login_as(client, STEAMID)

    first, second = session_cookie_header(client), session_cookie_header(client)

    assert "max-age=" in first and "max-age=" in second


def test_the_app_passes_its_cookie_settings_to_the_middleware():
    options = next(m.kwargs for m in app.user_middleware if m.cls is SessionMiddleware)

    assert options["max_age"] == settings.session_max_age_seconds
    assert options["https_only"] == settings.session_https_only
    assert options["same_site"] == "lax"


@pytest.mark.parametrize(
    "base_url, secure",
    [
        ("https://games.example", True),
        ("HTTPS://games.example", True),
        ("http://localhost:8000", False),
        ("http://games.example", False),
    ],
)
def test_the_secure_flag_follows_the_public_address(base_url, secure):
    built = Settings(
        steam_api_key="k",
        session_secret_key="s",
        user_id_encryption_key=settings.user_id_encryption_key,
        database_url="sqlite:///:memory:",
        app_base_url=base_url,
    )
    assert built.session_https_only is secure