"""Steam OpenID login verification.
Steam itself is replaced by a stub, so these never touch the network."""

import asyncio
import base64
import datetime
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.steam import auth as steam_auth
from app.config import settings
from app.db.session import Base, get_db
from app.main import app
from app.routers.auth import CALLBACK_PATH
from app.steam.client import STEAM_TIMEOUT, SteamUnavailableError

OUR_CALLBACK = f"{settings.app_base_url}{CALLBACK_PATH}"
STEAMID = "76561198000000000"


def nonce_issued(minutes_ago: float = 0.0, suffix: str = "abc") -> str:
    """A response nonce as Steam writes it: the UTC issue time, then random characters.
    `minutes_ago` backdates it (negative = future)."""
    issued = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes_ago)
    return issued.strftime("%Y-%m-%dT%H:%M:%SZ") + suffix


def callback_params(**overrides):
    """What Steam sends back after a genuine login for OUR callback;
       override fields to build attacks."""
    params = {
        "openid.ns": "http://specs.openid.net/auth/2.0",
        "openid.mode": "id_res",
        "openid.op_endpoint": "https://steamcommunity.com/openid/login",
        "openid.claimed_id": f"https://steamcommunity.com/openid/id/{STEAMID}",
        "openid.identity": f"https://steamcommunity.com/openid/id/{STEAMID}",
        "openid.return_to": OUR_CALLBACK,
        "openid.response_nonce": nonce_issued(),
        "openid.assoc_handle": "1234567890",
        "openid.signed": "signed,op_endpoint,claimed_id,identity,return_to,response_nonce,assoc_handle",
        "openid.sig": "abc=",
    }
    params.update(overrides)
    return params


@pytest.fixture
def steam(monkeypatch):
    """Stub Steam's check_authentication endpoint.
    Records every call; answers is_valid:true unless told otherwise."""
    state = {"calls": [], "answer": "ns:http://specs.openid.net/auth/2.0\nis_valid:true\n"}

    async def fake_post(self, url, **kwargs):
        state["calls"].append((url, kwargs.get("data")))
        return httpx.Response(200, text=state["answer"], request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    return state


def verify(params, expected=OUR_CALLBACK):
    return asyncio.run(steam_auth.verify_login_callback(params, expected))


# ---- freshness of the assertion ----------------------------------------------------------------------------------------------------


def test_a_recent_assertion_is_accepted(steam):
    assert verify(callback_params(**{"openid.response_nonce": nonce_issued(minutes_ago=9)})) == STEAMID


@pytest.mark.parametrize("minutes_ago", [11, 60, 60 * 24])
def test_an_old_assertion_is_refused_without_calling_steam(steam, minutes_ago):
    """A login URL that leaks later (history, logs, a screenshot) must stop working; and we don't spend a request finding out."""
    assert verify(callback_params(**{"openid.response_nonce": nonce_issued(minutes_ago=minutes_ago)})) is None
    assert steam["calls"] == []


def test_a_little_clock_skew_is_tolerated_but_not_a_lot(steam):
    assert verify(callback_params(**{"openid.response_nonce": nonce_issued(minutes_ago=-1)})) == STEAMID
    assert verify(callback_params(**{"openid.response_nonce": nonce_issued(minutes_ago=-5)})) is None


@pytest.mark.parametrize("nonce", ["", "abc", "not-a-date-at-all!!!!!!", "2026-13-45T99:99:99Zabc", "2026-10-06 10:00:00Zabc"])
def test_a_nonce_without_a_readable_timestamp_is_refused(steam, nonce):
    assert verify(callback_params(**{"openid.response_nonce": nonce})) is None
    assert steam["calls"] == []


def test_the_nonce_must_be_among_the_signed_fields(steam):
    """Otherwise someone could swap in a fresh-looking nonce without invalidating Steam's signature."""
    signed = "signed,op_endpoint,claimed_id,identity,return_to,assoc_handle"
    assert verify(callback_params(**{"openid.signed": signed})) is None
    assert steam["calls"] == []


def test_the_window_boundaries_use_the_documented_constants(steam):
    now = datetime.datetime(2026, 10, 10, 12, 0, 0, tzinfo=datetime.timezone.utc)
    edge = (now - steam_auth.NONCE_MAX_AGE).strftime("%Y-%m-%dT%H:%M:%SZ")
    just_over = (now - steam_auth.NONCE_MAX_AGE - datetime.timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def ok(nonce):
        return asyncio.run(steam_auth.verify_login_callback(callback_params(**{"openid.response_nonce": nonce}), OUR_CALLBACK, now=now))

    assert ok(edge + "x") == STEAMID
    assert ok(just_over + "x") is None


def test_a_genuine_login_for_our_callback_returns_the_steamid(steam):
    assert verify(callback_params()) == STEAMID
    url, sent = steam["calls"][0]
    assert url == steam_auth.STEAM_OPENID_URL and sent["openid.mode"] == "check_authentication"  # Steam is asked to confirm it


def test_an_assertion_issued_for_another_site_is_rejected_without_even_asking_steam(steam):
    # The replay attack: a genuine, valid assertion - but minted for the attacker's site.
    assert verify(callback_params(**{"openid.return_to": "https://evil.example/auth/steam/callback"})) is None
    assert steam["calls"] == []


def test_the_same_callback_on_another_path_or_host_is_rejected(steam):
    assert verify(callback_params(**{"openid.return_to": f"{settings.app_base_url}/other"})) is None
    assert verify(callback_params(**{"openid.return_to": "http://localhost.evil.example" + CALLBACK_PATH})) is None
    assert steam["calls"] == []


def test_host_case_and_a_trailing_slash_do_not_matter(steam):
    shouting = OUR_CALLBACK.replace("localhost", "LOCALHOST") + "/"
    assert verify(callback_params(**{"openid.return_to": shouting})) == STEAMID


def test_return_to_must_be_one_of_the_fields_steam_signed(steam):
    # If return_to weren't signed it could be forged without breaking the signature, so the check above would mean nothing.
    unsigned = "signed,op_endpoint,claimed_id,identity,response_nonce,assoc_handle"
    assert verify(callback_params(**{"openid.signed": unsigned})) is None
    assert verify(callback_params(**{"openid.signed": ""})) is None
    assert steam["calls"] == []


@pytest.mark.parametrize("mode", ["cancel", "setup_needed", "checkid_setup", ""])
def test_only_a_positive_assertion_counts(steam, mode):
    assert verify(callback_params(**{"openid.mode": mode})) is None
    assert steam["calls"] == []


@pytest.mark.parametrize(
    "claimed_id",
    ["", "https://evil.example/openid/id/76561198000000000", "https://steamcommunity.com/openid/id/abc", "https://steamcommunity.com/openid/id/123/extra"],
)
def test_the_claimed_id_must_be_a_steam_profile(steam, claimed_id):
    assert verify(callback_params(**{"openid.claimed_id": claimed_id})) is None


def test_steam_saying_the_assertion_is_not_valid_rejects_it(steam):
    steam["answer"] = "ns:http://specs.openid.net/auth/2.0\nis_valid:false\n"
    assert verify(callback_params()) is None


# ---- through the real route ------------------------------------------------------------------------------------------------------


@pytest.fixture
def client(steam, monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    app.dependency_overrides[get_db] = lambda: session

    async def no_name(steamid, api_key):
        return None

    monkeypatch.setattr("app.routers.common.get_persona_name", no_name)  # the display-name lookup would otherwise try the network
    yield TestClient(app, follow_redirects=False)
    app.dependency_overrides.clear()
    session.close()


def signed_in(response) -> bool:
    """Whether the cookie this response set says who is logged in.
    (Not "is there a cookie": once the terms box has been ticked the session is never empty, so the cookie is sent on every answer.)"""
    raw = response.cookies.get("session")
    return raw is not None and "steamid" in json.loads(base64.b64decode(raw.split(".")[0]))


def test_the_callback_route_logs_in_a_genuine_assertion(client, accept_terms):
    accept_terms(client)
    response = client.get(CALLBACK_PATH, params=callback_params())

    assert response.status_code == 303 and response.headers["location"] == "/"
    assert signed_in(response)


def test_the_callback_route_refuses_a_replayed_assertion(client, accept_terms):
    accept_terms(client)
    response = client.get(CALLBACK_PATH, params=callback_params(**{"openid.return_to": "https://evil.example/cb"}))

    assert response.status_code == 303 and response.headers["location"] == "/?notice=login_failed"
    assert not signed_in(response)  # no login happened


def test_a_stale_assertion_is_a_failed_login_not_a_crash(client, accept_terms):
    accept_terms(client)
    response = client.get(CALLBACK_PATH, params=callback_params(**{"openid.response_nonce": nonce_issued(minutes_ago=30)}))

    assert response.headers["location"] == "/?notice=login_failed"
    assert not signed_in(response)


# ---- Steam unreachable -------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("failure", ["timeout", "refused", "http_503", "http_429"])
def test_not_being_able_to_ask_steam_is_an_outage_not_an_invalid_login(monkeypatch, failure):
    async def fake_post(self, url, **kwargs):
        if failure == "timeout":
            raise httpx.ReadTimeout("slow")
        if failure == "refused":
            raise httpx.ConnectError("refused")
        return httpx.Response(int(failure.split("_")[1]), text="", request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    with pytest.raises(SteamUnavailableError):
        verify(callback_params())


def test_a_4xx_from_steam_means_the_login_is_invalid(monkeypatch):
    async def fake_post(self, url, **kwargs):
        return httpx.Response(400, text="bad request", request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    assert verify(callback_params()) is None


def test_the_verification_call_has_a_timeout(monkeypatch, steam):
    seen = []
    real_init = httpx.AsyncClient.__init__

    def spy(self, *args, **kwargs):
        seen.append(kwargs.get("timeout"))
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", spy)

    verify(callback_params())

    assert seen == [STEAM_TIMEOUT]


def test_the_callback_route_shows_the_steam_unavailable_page_instead_of_a_login_error(client, accept_terms, monkeypatch):
    accept_terms(client)
    async def fake_post(self, url, **kwargs):
        raise httpx.ConnectTimeout("Steam is down")

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    response = client.get(CALLBACK_PATH, params=callback_params())

    assert response.status_code == 503
    assert "Steam isn't answering" in response.text
    assert 'action="/auth/steam/login" method="post"' in response.text  # a way to retry (a button: signing in is a POST now)
    assert not signed_in(response)  # nobody got logged in


def test_a_failed_login_is_explained_on_the_page_it_lands_on(client):
    """The callback redirects a failed login to /?notice=login_failed; before, that redirect target showed nothing at all."""
    landing = client.get("/?notice=login_failed", headers={"accept": "text/html"}).text

    assert "Steam login didn&#39;t go through" in landing or "Steam login didn't go through" in landing
    assert 'class="steam-signin"' in landing  # and the way to try again is right there