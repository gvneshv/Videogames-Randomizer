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
        client = TestClient(app, follow_redirects=False)
        client.post("/auth/steam/login", data={"accept": "1"})  # ticked the box and left for Steam: the callback refuses a browser that did not
        return client

    yield make
    app.dependency_overrides.clear()


def forge_cookie(client: TestClient, payload: dict) -> None:
    """Put a correctly SIGNED cookie with an arbitrary payload in the jar: what a bug (not an attacker without the key) could produce."""
    data = base64.b64encode(json.dumps(payload).encode("utf-8"))
    client.cookies.clear()  # replace, never add a second "session" cookie
    client.cookies.set("session", TimestampSigner("test-secret").sign(data).decode("utf-8"))


def is_signed_in(client: TestClient) -> bool:
    html = client.get("/", headers=BROWSER).text
    assert (SIGNED_IN in html) != (SIGN_IN_BUTTON in html)  # exactly one of the two states is shown
    return SIGNED_IN in html


def set_cookie_headers(response) -> list[str]:
    return response.headers.get_list("set-cookie")


# ---- what a cookie must prove ---------------------------------------------------------------------------------------------------------


def test_a_cookie_that_names_an_existing_sign_in_is_a_login(device, login_as):
    client = device()
    login_as(client, STEAMID)

    assert is_signed_in(client)


def test_a_leftover_version_in_the_cookie_is_ignored(device, db):
    """Cookies issued while a per-user counter existed still carry it ("sv"); the sign-in they name is what counts now."""
    sid = crud.create_session(db, STEAMID, "Firefox on Linux", datetime.timedelta(days=30))
    client = device()
    forge_cookie(client, {"steamid": STEAMID, "sv": 7, "sid": sid})

    assert is_signed_in(client)


def test_a_revoked_cookie_is_not_a_login_and_is_cleared(device, login_as, db):
    client = device()
    login_as(client, STEAMID)
    crud.revoke_all_sessions(db, STEAMID)

    response = client.get("/", headers=BROWSER)

    assert SIGN_IN_BUTTON in response.text
    cleared = [h for h in set_cookie_headers(response) if h.startswith("session=null")]
    assert cleared and "1970" in cleared[0]  # the browser is told to drop it, so it stops sending a dead cookie


@pytest.mark.parametrize(
    "payload",
    [
        {"steamid": STEAMID},  # cookie from before the devices list existed: no sign-in named
        {"steamid": STEAMID, "sv": 0},  # the format from before that: a counter, still no sign-in
        {"sid": "x"},  # no user at all
        {"steamid": 76561198000000000, "sid": "x"},  # a number instead of a string
        {"steamid": ["x"], "sid": "x"},
    ],
)
def test_a_cookie_that_does_not_name_a_user_and_a_sign_in_is_not_a_login(device, payload):
    client = device()
    forge_cookie(client, payload)

    assert not is_signed_in(client)


def test_a_valid_cookie_for_a_user_who_does_not_exist_is_not_a_login(device, login_as):
    client = device()
    login_as(client, "76561198999999999")

    assert not is_signed_in(client)


def test_a_stale_cookie_cannot_recreate_a_deleted_user(device, login_as, db, monkeypatch):
    """The old behavior: endpoints called get_or_create_user, so any still-signed cookie quietly brought a deleted account back."""

    async def must_not_be_called(steamid, api_key):
        raise AssertionError("Steam must not be called for someone who is not logged in")

    monkeypatch.setattr("app.routers.library.get_owned_games", must_not_be_called)
    client = device()
    login_as(client, STEAMID)
    crud.delete_user(db, STEAMID)  # the real deletion path: it also removes the sign-in row (PostgreSQL enforces the foreign key, SQLite does not)

    response = client.post("/games/refresh")

    assert response.headers["location"] == "/"
    assert db.get(User, STEAMID) is None


def test_every_endpoint_refuses_a_revoked_cookie(device, login_as, db, monkeypatch):
    async def must_not_be_called(steamid, api_key):
        raise AssertionError("Steam must not be called for someone who is not logged in")

    monkeypatch.setattr("app.routers.library.get_owned_games", must_not_be_called)
    client = device()
    login_as(client, STEAMID)
    crud.revoke_all_sessions(db, STEAMID)

    assert client.post("/games/inclusion", json={"include": [1]}).status_code == 401
    assert client.post("/games/refresh").headers["location"] == "/"
    assert client.post("/randomize").status_code == 401


# ---- logging out ---------------------------------------------------------------------------------------------------------------------


def test_logging_out_removes_this_browsers_cookie(device, login_as):
    client = device()
    login_as(client, STEAMID)

    response = client.post("/logout")

    assert response.status_code == 303 and response.headers["location"] == "/"
    assert any(h.startswith("session=null") for h in set_cookie_headers(response))


def test_plain_logout_ends_only_this_sign_in(device, login_as, db):
    """'Log out' ends THIS device's sign-in; the user's other devices stay signed in (they have sign-ins of their own)."""
    browser, other_device = device(), device()
    login_as(browser, STEAMID)
    login_as(other_device, STEAMID)

    browser.post("/logout")

    assert not is_signed_in(browser)
    assert is_signed_in(other_device)
    assert len(crud.list_sessions(db, STEAMID)) == 1


def test_plain_logout_also_kills_a_copy_of_that_same_cookie(device, login_as):
    """The sign-in row is deleted, so a copied cookie (the same value in another jar) stops working at once.
    Before the devices list it kept working until it expired."""
    browser, stolen_copy = device(), device()
    login_as(browser, STEAMID)
    stolen_copy.cookies.set("session", browser.cookies["session"])
    assert is_signed_in(stolen_copy)

    browser.post("/logout")

    assert not is_signed_in(stolen_copy)


def test_logging_out_other_devices_ends_every_other_login_and_keeps_this_one(device, login_as, db):
    laptop, phone, tablet = device(), device(), device()
    mine = login_as(laptop, STEAMID)
    login_as(phone, STEAMID)
    login_as(tablet, STEAMID)

    response = laptop.post("/logout/others")

    assert response.status_code == 303 and response.headers["location"] == "/settings"  # still signed in, so back to the page with the list
    assert [row.id for row in crud.list_sessions(db, STEAMID)] == [mine]
    assert is_signed_in(laptop)
    assert not is_signed_in(phone)
    assert not is_signed_in(tablet)


def test_logging_out_other_devices_does_not_touch_other_users(device, login_as, db):
    other = "76561198000000001"
    crud.get_or_create_user(db, other)
    mine, theirs = device(), device()
    login_as(mine, STEAMID)
    login_as(theirs, other)

    mine.post("/logout/others")

    assert len(crud.list_sessions(db, STEAMID)) == 1
    assert len(crud.list_sessions(db, other)) == 1
    assert is_signed_in(mine) and is_signed_in(theirs)


def test_logging_out_other_devices_while_logged_out_changes_nothing(device, db):
    sid = crud.create_session(db, STEAMID, "Firefox on Linux", datetime.timedelta(days=30))
    client = device()  # a visitor with no cookie at all

    response = client.post("/logout/others")

    assert response.headers["location"] == "/"
    assert [row.id for row in crud.list_sessions(db, STEAMID)] == [sid]  # a visitor without a login of their own cannot sign anyone out


def test_a_revoked_cookie_cannot_sign_the_real_owner_out_again(device, login_as, db):
    """Someone holding an already-revoked cookie is not logged in, so "Log out other devices" from it does nothing (and must not hit the owner's NEW sign-ins)."""
    stolen = device()
    login_as(stolen, STEAMID)
    crud.revoke_all_sessions(db, STEAMID)
    owner = device()
    login_as(owner, STEAMID)  # the owner signs in again

    stolen.post("/logout/others")

    assert is_signed_in(owner)


@pytest.mark.parametrize("path", ["/logout", "/logout/others"])
def test_logging_out_is_not_available_through_a_link(device, login_as, path):
    """A GET that signs people out can be triggered by any page that embeds an image or a link."""
    client = device()
    login_as(client, STEAMID)

    assert client.get(path, headers=BROWSER).status_code in (404, 405)
    assert is_signed_in(client)


def test_log_out_is_on_the_main_page_and_log_out_other_devices_only_in_the_settings(device, login_as):
    """"Log out" (this browser) is on the main page; "Log out other devices" is only on the settings page (templates/settings.html).
    Both are POST forms, never links."""
    client = device()
    login_as(client, STEAMID)

    index = client.get("/", headers=BROWSER).text
    settings_html = client.get("/settings", headers=BROWSER).text

    assert '<form action="/logout" method="post"' in index
    assert "/logout/others" not in index
    assert '<form action="/logout/others" method="post"' in settings_html
    assert 'href="/logout"' not in index + settings_html and 'href="/logout/others"' not in index + settings_html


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


def test_signing_in_after_having_logged_out_everywhere_twice_works(device, steam_says_valid, db):
    crud.revoke_all_sessions(db, STEAMID)
    crud.revoke_all_sessions(db, STEAMID)
    client = device()

    response = client.get(CALLBACK_PATH, params=genuine_callback())

    assert response.status_code == 303
    assert is_signed_in(client)


def test_signing_in_after_logging_out_works_again(device, steam_says_valid):
    client = device()
    client.get(CALLBACK_PATH, params=genuine_callback())
    client.post("/logout")
    assert not is_signed_in(client)
    client.post("/auth/steam/login", data={"accept": "1"})  # signing in again starts from the form again: the box is ticked every time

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
    forge_cookie(client, {"steamid": other, "leftover": "x", "terms_accepted": True})

    client.get(CALLBACK_PATH, params=genuine_callback())
    html = client.get("/", headers=BROWSER).text

    assert f"SteamID {STEAMID}" in html and other not in html


# ---- the sign-in row behind a cookie (the devices list) ---------------------------------------------------------------------------------


def test_signing_in_records_the_device_and_puts_its_id_in_the_cookie(device, steam_says_valid, db):
    client = device()

    client.get(CALLBACK_PATH, params=genuine_callback(), headers={"user-agent": "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0"})

    (row,) = crud.list_sessions(db, STEAMID)
    assert row.device == "Firefox on Linux"
    payload = json.loads(base64.b64decode(client.cookies["session"].split(".")[0]))
    assert payload["sid"] == row.id and is_signed_in(client)


def test_the_raw_user_agent_is_never_stored(device, steam_says_valid, db):
    secret_looking = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36 SomeIdentifier/12345-unique"

    device().get(CALLBACK_PATH, params=genuine_callback(), headers={"user-agent": secret_looking})

    (row,) = crud.list_sessions(db, STEAMID)
    assert row.device == "Chrome on Windows" and "12345" not in row.device


def test_two_sign_ins_are_two_devices_and_signing_out_one_leaves_the_other(device, steam_says_valid, db):
    laptop, phone = device(), device()
    laptop.get(CALLBACK_PATH, params=genuine_callback())
    phone.get(CALLBACK_PATH, params=genuine_callback())
    assert len(crud.list_sessions(db, STEAMID)) == 2

    laptop.post("/logout")

    assert not is_signed_in(laptop) and is_signed_in(phone)


def test_a_failed_sign_in_records_nothing(device, db, monkeypatch):
    async def invalid(*args, **kwargs):
        return None

    monkeypatch.setattr("app.routers.auth.verify_login_callback", invalid)

    device().get(CALLBACK_PATH, params=genuine_callback())

    assert crud.list_sessions(db, STEAMID) == []


@pytest.mark.parametrize(
    "sid",
    [
        None,  # a cookie from before the devices list existed: no sign-in named
        "no-such-session",
        "",
        123,
        ["x"],
        True,
    ],
)
def test_a_cookie_whose_sign_in_does_not_exist_is_not_a_login(device, sid):
    client = device()
    payload = {"steamid": STEAMID}
    if sid is not None:
        payload["sid"] = sid
    forge_cookie(client, payload)

    assert not is_signed_in(client)


def test_another_users_sign_in_id_does_not_make_you_signed_in(device, login_as, db):
    """The cookie names a user AND a sign-in; the pair must match.
    Knowing (or guessing) someone else's id gets an attacker nothing."""
    other = "76561198000000001"
    crud.get_or_create_user(db, other)
    victim = device()
    victims_sid = login_as(victim, other)
    attacker = device()
    forge_cookie(attacker, {"steamid": STEAMID, "sid": victims_sid})

    assert not is_signed_in(attacker)
    assert is_signed_in(victim)


def test_a_deleted_sign_in_is_noticed_on_the_very_next_request(device, login_as, db):
    client = device()
    sid = login_as(client, STEAMID)
    assert is_signed_in(client)

    crud.delete_session(db, STEAMID, sid)

    assert not is_signed_in(client)


def test_a_rejected_sign_in_cookie_is_cleared(device, login_as, db):
    client = device()
    sid = login_as(client, STEAMID)
    crud.delete_session(db, STEAMID, sid)

    response = client.get("/", headers=BROWSER)

    assert any(h.startswith("session=null") for h in set_cookie_headers(response))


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
