"""Steam Web API client tests.
The network is replaced by a stub, so these never touch Steam."""

import asyncio

import httpx
import pytest

from app import steam_client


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


def owned():
    return asyncio.run(steam_client.get_owned_games("76561198000000000", "key"))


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


def test_a_rejected_api_key_is_not_disguised_as_a_steam_outage(monkeypatch):
    """403 means our key/config is wrong.
    That must stay a loud error, or it would look like 'Steam is down' forever."""
    stub_steam(monkeypatch, status=403, payload={})
    with pytest.raises(httpx.HTTPStatusError):
        owned()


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