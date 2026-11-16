"""Steam Web API client tests.
The network is replaced by a stub, so these never touch Steam."""

import asyncio
import logging
import traceback

import httpx
import pytest

from app.steam import client as steam_client


def stub_steam(monkeypatch, *, status=200, payload=None, error=None):
    """Make every httpx.AsyncClient.get return the given response (or raise `error`)."""

    async def fake_get(self, url, **kwargs):
        if error:
            raise error
        return httpx.Response(status, json=payload, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)


def get_name():
    return asyncio.run(steam_client.get_persona_name("76561198000000000", "key"))


def test_persona_name_is_read_from_the_first_player(monkeypatch):
    stub_steam(monkeypatch, payload={"response": {"players": [{"steamid": "76561198000000000", "personaname": "Алекс"}]}})
    assert get_name() == "Алекс"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"payload": {"response": {"players": []}}},  # unknown or hidden account
        {"payload": {"response": {}}},
        {"payload": {"response": {"players": [{"steamid": "1"}]}}},  # player without a name
        {"status": 500, "payload": {}},  # Steam is down
        {"error": httpx.ConnectError("no network")},
    ],
)
def test_persona_name_is_none_on_any_failure(monkeypatch, kwargs):
    stub_steam(monkeypatch, **kwargs)
    assert get_name() is None


# ---- get_owned_games ---------------------------------------------------------------------------------------------------------------


SECRET = "TOP-SECRET-API-KEY-123"


def owned(api_key="key"):
    return asyncio.run(steam_client.get_owned_games("76561198000000000", api_key))


def test_owned_games_are_parsed(monkeypatch):
    stub_steam(monkeypatch, payload={"response": {"games": [{"appid": 10, "name": "Half-Life"}]}})

    games = owned()

    assert [(g.appid, g.name) for g in games] == [(10, "Half-Life")]


def test_a_private_profile_is_an_empty_library_not_an_error(monkeypatch):
    stub_steam(monkeypatch, payload={"response": {}})
    assert owned() == []


@pytest.mark.parametrize(
    "kwargs",
    [
        {"status": 500, "payload": {}},
        {"status": 503, "payload": {}},
        {"status": 429, "payload": {}},  # rate limited by Steam
        {"error": httpx.ConnectTimeout("slow")},
        {"error": httpx.ConnectError("no network")},
        {"error": httpx.ReadTimeout("Steam accepted the connection and never answered")},
    ],
)
def test_steam_trouble_is_reported_as_unavailable(monkeypatch, kwargs):
    stub_steam(monkeypatch, **kwargs)
    with pytest.raises(steam_client.SteamUnavailableError):
        owned()


def test_a_200_with_a_body_that_is_not_json_counts_as_unavailable(monkeypatch):
    async def fake_get(self, url, **kwargs):
        return httpx.Response(200, text="<html>maintenance</html>", request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)

    with pytest.raises(steam_client.SteamUnavailableError):
        owned()


@pytest.mark.parametrize("status", [401, 403, 400])
def test_a_rejected_request_is_not_disguised_as_a_steam_outage(monkeypatch, status):
    """401/403 mean our API key/config is wrong.
    That must stay a loud error, or it would look like 'Steam is down' forever."""
    stub_steam(monkeypatch, status=status, payload={})

    with pytest.raises(steam_client.SteamRequestError) as info:
        owned()

    assert info.value.status_code == status
    assert not isinstance(info.value, steam_client.SteamUnavailableError)


@pytest.mark.parametrize("status", [401, 403, 429, 500, 503])
def test_the_api_key_never_appears_in_errors_or_their_tracebacks(monkeypatch, status):
    """httpx's own message embeds the full URL, and Steam wants the key in the query string.
    Both our errors must be key-free."""
    stub_steam(monkeypatch, status=status, payload={})

    with pytest.raises((steam_client.SteamRequestError, steam_client.SteamUnavailableError)) as info:
        owned(api_key=SECRET)

    full_report = "".join(traceback.format_exception(info.value))  # includes any chained original exception
    assert SECRET not in full_report
    assert info.value.__cause__ is None


def test_a_transport_failure_message_has_no_key_either(monkeypatch):
    stub_steam(monkeypatch, error=httpx.ConnectTimeout("timed out"))

    with pytest.raises(steam_client.SteamUnavailableError) as info:
        owned(api_key=SECRET)

    assert SECRET not in "".join(traceback.format_exception(info.value))


def test_the_app_keeps_httpx_from_logging_request_urls(caplog):
    """httpx logs 'GET <url>' at INFO, key included.
    Importing the app must silence that, whatever the logging setup."""
    import app.main  # noqa: F401  (the import is what configures the logger)

    async def call():
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json={}))
        async with httpx.AsyncClient(transport=transport) as client:
            await client.get("https://api.steampowered.com/x", params={"key": SECRET})

    with caplog.at_level(logging.INFO):  # as a deployment with INFO logging would run
        asyncio.run(call())

    assert SECRET not in caplog.text


def test_every_steam_call_has_a_timeout(monkeypatch):
    seen = []
    real_init = httpx.AsyncClient.__init__

    def spy(self, *args, **kwargs):
        seen.append(kwargs.get("timeout"))
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", spy)
    stub_steam(monkeypatch, payload={"response": {}})

    owned()
    get_name()

    assert seen == [steam_client.STEAM_TIMEOUT, steam_client.STEAM_TIMEOUT]