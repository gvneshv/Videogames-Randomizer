"""Steam Web API client — just the one call this MVP needs.

Docs: https://steamcommunity.com/dev

Note:
GetOwnedGames only returns results if the target account's "game details" privacy setting is Public.
A Friends-only or Private profile returns an empty game list with no error — that's a Steam-side restriction, not something we can work around server-side.
"""

import httpx

# Every call to Steam gets a deadline.
# Without one, a Steam outage that accepts connections but never answers would hold a request (and a sync slot) open indefinitely,
# which is how one slow dependency takes a whole server down.
STEAM_TIMEOUT = 10.0

GET_OWNED_GAMES_URL = "https://api.steampowered.com/IPlayerService/GetOwnedGames/v0001/"
GET_PLAYER_SUMMARIES_URL = "https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v0002/"


class SteamUnavailableError(Exception):
    """Steam did not give a usable answer: timeout, network failure, HTTP 429 (rate limited) or a 5xx.

    This is "try again later", not "the user did something wrong", so callers show a friendly retry message instead of an error page,
    and must not count the attempt against the user (see crud.release_sync_claim).
    Other failures (e.g. 401/403 from a bad API key) are deliberately NOT mapped to this:
    they are our bug or config problem and should surface loudly (as SteamRequestError) rather than look like a Steam outage.
    """


class SteamRequestError(Exception):
    """Steam rejected our request: a wrong or revoked API key (401/403), a malformed request, ...

    This is a bug or misconfiguration on OUR side, so it is not retried and not shown as "Steam is down".
    The app answers it with its own themed page and an ERROR log line (`steam_rejected` in app/main.py), so the owner finds out.
    It carries only the HTTP status on purpose: httpx's own error text contains the full request URL,
    and Steam's Web API takes the API key as a query parameter, so letting the original exception propagate would write the key into tracebacks and logs.
    """

    def __init__(self, status_code: int):
        super().__init__(f"Steam rejected the request (HTTP {status_code}); check STEAM_API_KEY")
        self.status_code = status_code


def describe_failure(exc: httpx.HTTPError) -> str:
    """A short, secret-free description of a failed Steam call, safe to put in exception messages and logs.

    Never use str(exc) for these errors: for HTTP status errors it embeds the request URL, API key included.
    """
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    return type(exc).__name__


def is_steam_outage(exc: httpx.HTTPError) -> bool:
    """True if `exc` means "Steam is overloaded or down" rather than "our request was wrong"."""
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return status == 429 or status >= 500
    return isinstance(exc, httpx.TransportError)  # timeouts, DNS, connection refused/reset, ...


class Game:
    def __init__(self, appid: int, name: str):
        self.appid = appid
        self.name = name


async def get_owned_games(steamid: str, api_key: str) -> list[Game]:
    """Fetch the list of games a Steam account owns.

    Returns an empty list if the profile's game details aren't public, or if the account owns no games.
    Raises SteamUnavailableError if Steam times out, is unreachable, rate-limits us (429) or fails (5xx),
    and SteamRequestError for any other HTTP error status (typically a bad API key).
    Both are raised `from None`: the original httpx exception carries the API key in its URL (see SteamRequestError).
    """
    params = {
        "key": api_key,
        "steamid": steamid,
        "include_appinfo": 1,
        "include_played_free_games": 1,
        "format": "json",
    }

    try:
        async with httpx.AsyncClient(timeout=STEAM_TIMEOUT) as client:
            response = await client.get(GET_OWNED_GAMES_URL, params=params)
            response.raise_for_status()
        games_raw = response.json().get("response", {}).get("games", [])
    except httpx.HTTPError as exc:
        if is_steam_outage(exc):
            raise SteamUnavailableError(describe_failure(exc)) from None
        if isinstance(exc, httpx.HTTPStatusError):
            raise SteamRequestError(exc.response.status_code) from None
        raise
    except ValueError:  # a 200 whose body isn't JSON is unusable either way, so it counts as an outage too
        raise SteamUnavailableError("Steam returned a non-JSON response") from None

    return [Game(appid=g["appid"], name=g["name"]) for g in games_raw]


async def get_persona_name(steamid: str, api_key: str) -> str | None:
    """Fetch the account's public display name (Steam calls it the "persona name").

    Best-effort by design: returns None on any network, HTTP or parsing failure, or when the profile has no name.
    A missing display name must never block a login or a library refresh - callers just keep showing what they had.
    """
    params = {"key": api_key, "steamids": steamid, "format": "json"}
    try:
        async with httpx.AsyncClient(timeout=STEAM_TIMEOUT) as client:
            response = await client.get(GET_PLAYER_SUMMARIES_URL, params=params)
            response.raise_for_status()
        players = response.json().get("response", {}).get("players", [])
    except (httpx.HTTPError, ValueError):
        return None
    return players[0].get("personaname") if players else None