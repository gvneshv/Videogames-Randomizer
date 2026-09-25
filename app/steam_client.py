"""Steam Web API client — just the one call this MVP needs.

Docs: https://steamcommunity.com/dev

Note:
GetOwnedGames only returns results if the target account's "game details" privacy setting is Public.
A Friends-only or Private profile returns an empty game list with no error — that's a Steam-side restriction, not something we can work around server-side.
"""

import httpx

GET_OWNED_GAMES_URL = "https://api.steampowered.com/IPlayerService/GetOwnedGames/v0001/"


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
