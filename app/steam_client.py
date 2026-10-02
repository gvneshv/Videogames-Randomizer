"""Steam Web API client — just the one call this MVP needs.

Docs: https://steamcommunity.com/dev

Note:
GetOwnedGames only returns results if the target account's "game details" privacy setting is Public.
A Friends-only or Private profile returns an empty game list with no error — that's a Steam-side restriction, not something we can work around server-side.
"""

import httpx

GET_OWNED_GAMES_URL = "https://api.steampowered.com/IPlayerService/GetOwnedGames/v0001/"
GET_PLAYER_SUMMARIES_URL = "https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v0002/"


class Game:
    def __init__(self, appid: int, name: str):
        self.appid = appid
        self.name = name


async def get_owned_games(steamid: str, api_key: str) -> list[Game]:
    """Fetch the list of games a Steam account owns.

    Returns an empty list if the profile's game details aren't public, or if the account owns no games.
    """
    params = {
        "key": api_key,
        "steamid": steamid,
        "include_appinfo": 1,
        "include_played_free_games": 1,
        "format": "json",
    }

    async with httpx.AsyncClient() as client:
        response = await client.get(GET_OWNED_GAMES_URL, params=params)
        response.raise_for_status()

    games_raw = response.json().get("response", {}).get("games", [])
    return [Game(appid=g["appid"], name=g["name"]) for g in games_raw]


async def get_persona_name(steamid: str, api_key: str) -> str | None:
    """Fetch the account's public display name (Steam calls it the "persona name").

    Best-effort by design: returns None on any network, HTTP or parsing failure, or when the profile has no name.
    A missing display name must never block a login or a library refresh - callers just keep showing what they had.
    """
    params = {"key": api_key, "steamids": steamid, "format": "json"}
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(GET_PLAYER_SUMMARIES_URL, params=params)
            response.raise_for_status()
        players = response.json().get("response", {}).get("players", [])
    except (httpx.HTTPError, ValueError):
        return None
    return players[0].get("personaname") if players else None