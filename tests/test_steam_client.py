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