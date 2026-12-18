"""Steam Web API client: the library, the display name, the wishlist and the store details of its games.

Docs: https://steamcommunity.com/dev

Note:
GetOwnedGames only returns results if the target account's "game details" privacy setting is Public.
A Friends-only or Private profile returns an empty game list with no error — that's a Steam-side restriction, not something we can work around server-side.
"""

import datetime
import json
from collections.abc import Sequence
from typing import Any, NamedTuple

import httpx

# Every call to Steam gets a deadline.
# Without one, a Steam outage that accepts connections but never answers would hold a request (and a sync slot) open indefinitely,
# which is how one slow dependency takes a whole server down.
STEAM_TIMEOUT = 10.0

GET_OWNED_GAMES_URL = "https://api.steampowered.com/IPlayerService/GetOwnedGames/v0001/"
GET_PLAYER_SUMMARIES_URL = "https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v0002/"
# Wishlist, as the real answers were recorded by scripts/probe_wishlist.py (2026-11-19):
# GetWishlist answers only WITH an API key (without one: HTTP 200, an empty `response` and the header `x-eresult: 15`), and its items carry `appid`, `priority`, `date_added` (seconds).
# GetItems answers the same with and without a key, and names the game (`name`) and prices it (`best_purchase_option.final_price_in_cents`, a STRING of digits).
GET_WISHLIST_URL = "https://api.steampowered.com/IWishlistService/GetWishlist/v1/"
GET_STORE_ITEMS_URL = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/"
# Tag id -> name.
# Recorded by scripts/probe_ddd.py (2026-11-26): works without a key, HTTP 200, `response.tags` = [{"tagid", "name"}], 446 entries in about 5 KB.
GET_TAG_LIST_URL = "https://api.steampowered.com/IStoreService/GetTagList/v1/"
# ProtonDB has no official API; this summary address is the one its own site uses
# (recorded 2026-11-26: `tier`, `bestReportedTier`, `trendingTier`, `confidence`, `score`, `total`; an unknown id is a 404 with an HTML body).
PROTONDB_SUMMARY_URL = "https://www.protondb.com/api/v1/reports/summaries/{appid}.json"
#: The store website's own JSON for one app.
#: Not part of the Web API: no documentation, no promise, one app per request, and Steam limits how often it may be asked.
#: It is the only answer we have recorded with the Metacritic score, the DLC list and the PEGI rating (scripts/probe_game_info.py, 2026-12-13).
STORE_PAGE_URL = "https://store.steampowered.com/api/appdetails"
#: PEGI's age marks. Anything else in that field is not shown.
PEGI_RATINGS = frozenset({"3", "7", "12", "16", "18"})
#: Where a link to a game's Metacritic page must point,
#: and how long it may be (the longest real ones seen are well under 200 characters; this is a cap, not a measurement).
METACRITIC_URL_PREFIX = "https://www.metacritic.com/"
METACRITIC_URL_MAX = 300
#: `categories.supported_player_categoryids`.
#: Read off the probe's answers: games played alone only carry just 2, while Portal 2 and Elden Ring also carry 1.
SINGLE_PLAYER_CATEGORY = 2
#: Multi-player, Co-op, PvP and MMO.
#: The broad one (1) comes with the others in every recorded answer; the rest are there in case a game lacks it.
MULTIPLAYER_CATEGORIES = frozenset({1, 9, 49, 20})
#: The tier words ProtonDB uses.
# Anything else in an answer is ignored rather than shown, because a changed vocabulary must not reach the page unreviewed.
PROTONDB_TIERS = ("platinum", "gold", "silver", "bronze", "borked", "pending")
#: How many tags are kept per game (Steam sends them most-voted first; the card shows the first few).
TAGS_PER_GAME = 12

# How many app ids go into one GetItems request.
# The ids travel in the URL (`input_json`), and nobody has measured where Steam refuses a long one,
# so this is a deliberately modest guess (about 2 KB of query string), not a known limit.
# One wishlist fetch makes ceil(games / 50) of these calls.
STORE_ITEMS_PER_REQUEST = 50
# The store the prices come from.
# One fixed country, because the answer is stored in the table every person shares (models.Game.price_usd_cents).
STORE_COUNTRY = "US"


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


class WishlistAccessError(Exception):
    """Steam answered a wishlist request with HTTP 200 but with an error in the `x-eresult` header (anything but 1).

    The recorded case is eresult 15, "access denied", which is what a request without a valid key gets.
    With a good key it should mean the person's wishlist is not visible to us (a private profile), but that has NOT been tested,
    so the router words the message as "could not read it", not as "it is private".
    It carries only the number: never a URL, which holds the key.
    """

    def __init__(self, eresult: str):
        super().__init__(f"Steam refused to show the wishlist (eresult {eresult})")
        self.eresult = eresult


class WishlistEntry(NamedTuple):
    """One game on a wishlist, as Steam lists it."""

    appid: int
    priority: int
    # Naive UTC, like every datetime in the database; None if Steam sent no usable value.
    date_added: datetime.datetime | None


class StoreItem(NamedTuple):
    """What `GetItems` says about one game.
    `name` is None for an app the store does not know (or does not show);
    `price_usd_cents` is None when there is no price (free, not for sale, unreleased)."""

    appid: int
    name: str | None
    price_usd_cents: int | None
    # The sale part of the price; all None when the game is not discounted (see _sale_of).
    # `price_usd_cents` is the sale price when these are set.
    price_original_usd_cents: int | None = None
    price_discount_pct: int | None = None
    price_discount_ends_at: datetime.datetime | None = None
    # The wide store header's path under SCREENSHOT_BASE (routers/game_details.py), only when `get_store_items` was asked for assets (see _asset_path).
    header_path: str | None = None


def _from_steam_seconds(value: Any) -> datetime.datetime | None:
    """Steam's Unix time (seconds) as naive UTC; None for anything that is not a sane number (a bool is not one)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    try:
        return datetime.datetime.fromtimestamp(value, datetime.timezone.utc).replace(tzinfo=None)
    except (OverflowError, OSError, ValueError):
        return None


def _inner(body: Any, key: str) -> list:
    """`body["response"][key]` if every step has the expected type, else an empty list: Steam's answers are not ours to trust."""
    response = body.get("response") if isinstance(body, dict) else None
    value = response.get(key) if isinstance(response, dict) else None
    return value if isinstance(value, list) else []


async def _get_json(url: str, params: dict[str, Any]) -> tuple[Any, httpx.Headers]:
    """GET `url` and return its parsed JSON and its headers, mapping failures like get_owned_games does.

    Raises SteamUnavailableError for an outage (timeout, network, 429, 5xx) and SteamRequestError for any other HTTP error status.
    Both `from None`: the original httpx exception carries the full URL, and the URL carries the API key.
    A body that is not JSON counts as an outage, as it does for the library.
    """
    try:
        async with httpx.AsyncClient(timeout=STEAM_TIMEOUT) as client:
            response = await client.get(url, params=params)
            response.raise_for_status()
        body = response.json()
    except httpx.HTTPError as exc:
        if is_steam_outage(exc):
            raise SteamUnavailableError(describe_failure(exc)) from None
        if isinstance(exc, httpx.HTTPStatusError):
            raise SteamRequestError(exc.response.status_code) from None
        raise
    except ValueError:
        raise SteamUnavailableError("Steam returned a non-JSON response") from None
    return body, response.headers


async def get_wishlist(steamid: str, api_key: str) -> list[WishlistEntry]:
    """Fetch the games on a person's Steam wishlist (appid, priority, date added), in the order Steam gives them.

    Needs the API key: without one Steam answers 200 with nothing in it, which looks exactly like an empty wishlist, so the `x-eresult` header decides.
    A header that is present and not "1" raises WishlistAccessError;
    a header that is absent is read as success (every recorded answer had it, but a missing header must not turn a good answer into an error).
    An empty `items` with eresult 1 is a genuinely empty wishlist.
    Raises SteamUnavailableError / SteamRequestError like get_owned_games.
    An entry without a usable integer appid is skipped; a repeated appid keeps its first entry.
    """
    body, headers = await _get_json(GET_WISHLIST_URL, {"key": api_key, "steamid": steamid})
    eresult = headers.get("x-eresult")
    if eresult is not None and eresult.strip() != "1":
        raise WishlistAccessError(eresult.strip()[:10])
    items = _inner(body, "items")
    entries: dict[int, WishlistEntry] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        appid = item.get("appid")
        if isinstance(appid, bool) or not isinstance(appid, int) or appid in entries:
            continue
        priority = item.get("priority")
        entries[appid] = WishlistEntry(
            appid=appid,
            priority=priority if isinstance(priority, int) and not isinstance(priority, bool) else 0,
            date_added=_from_steam_seconds(item.get("date_added")),
        )
    return list(entries.values())


def _digits(value: Any) -> int | None:
    """Steam sends prices as strings of digits ("749"); anything else is "unknown"."""
    return int(value) if isinstance(value, str) and value.isdigit() else None


def _sale_of(option: Any, final_cents: int | None) -> tuple[int | None, int | None, datetime.datetime | None]:
    """(original price in cents, percent off, when it ends) from a `best_purchase_option`, or three Nones when the game is not on sale.

    Recorded (scripts/probe_prices.py): a discounted option carries `original_price_in_cents` (string),
    `discount_pct` (int) and `active_discounts[].discount_end_date` (Unix seconds); an option at full price carries none of them.
    A sale is only believed when it makes sense: a positive percent, an original price above the final one,
    and Steam not asking to hide the percent (`hide_discount_pct_for_compliance`, `price_cannot_be_displayed_as_discount`: some regions must not show a discount). Anything else counts as "no sale", so a field Steam changes can only make the page show the plain price, never a wrong sale.
    The end is the EARLIEST end among the active discounts, because after that one the price is no longer the one we hold.
    """
    if not isinstance(option, dict) or final_cents is None:
        return None, None, None
    percent = option.get("discount_pct")
    original = _digits(option.get("original_price_in_cents"))
    if isinstance(percent, bool) or not isinstance(percent, int) or not 0 < percent < 100:
        return None, None, None
    if original is None or original <= final_cents:
        return None, None, None
    if option.get("hide_discount_pct_for_compliance") is True or option.get("price_cannot_be_displayed_as_discount") is True:
        return None, None, None
    ends = [
        moment
        for discount in (option.get("active_discounts") or [])
        if isinstance(discount, dict)
        for moment in [_from_steam_seconds(discount.get("discount_end_date"))]
        if moment is not None
    ]
    return original, percent, min(ends) if ends else None


def _asset_path(assets: dict[str, Any], key: str) -> str | None:
    """Where `assets` says the image `key` is, as a path under the image host: the `asset_url_format` with `${FILENAME}` replaced by the file name of `key`.
    None when either is missing or odd (the shape is the one `parse_store_details` already relies on, COVER_ASSET_KEYS)."""
    pattern, name = assets.get("asset_url_format"), assets.get(key)
    if isinstance(pattern, str) and FILENAME_PLACEHOLDER in pattern and isinstance(name, str) and name:
        return pattern.replace(FILENAME_PLACEHOLDER, name)
    return None


async def get_store_items(appids: Sequence[int], with_assets: bool = False) -> list[StoreItem]:
    """Names and US prices for the given app ids, in batches of STORE_ITEMS_PER_REQUEST.
    No API key is needed (recorded: the answer is the same with and without).
    `with_assets` also asks for the images, so each item carries `header_path`: games released lately keep their images in a hash-named folder,
    and the fixed address `steam/apps/ID/header.jpg` answers 404 for them (the same thing as the cover of a new game, see COVER_ASSET_KEYS).

    The request is the one the probe recorded (`include_basic_info`), because the answer's shape is only known for that request.
    An app Steam does not answer for is simply absent from the result; one it answers for with `success` other than 1 comes back with `name` None.
    A price is read from `best_purchase_option.final_price_in_cents`, which Steam sends as a string of digits; anything else means "no price".
    The sale (original price, percent, end) comes from the same option, see _sale_of.
    Raises SteamUnavailableError / SteamRequestError like get_owned_games.
    """
    found: dict[int, StoreItem] = {}
    unique = list(dict.fromkeys(appids))
    for start in range(0, len(unique), STORE_ITEMS_PER_REQUEST):
        batch = unique[start : start + STORE_ITEMS_PER_REQUEST]
        request = {
            "ids": [{"appid": appid} for appid in batch],
            "context": {"language": "english", "country_code": STORE_COUNTRY},
            "data_request": {"include_basic_info": True, **({"include_assets": True} if with_assets else {})},
        }
        body, _headers = await _get_json(GET_STORE_ITEMS_URL, {"input_json": json.dumps(request)})
        for item in _inner(body, "store_items"):
            if not isinstance(item, dict):
                continue
            appid = item.get("appid", item.get("id"))
            if isinstance(appid, bool) or not isinstance(appid, int):
                continue
            known = item.get("success") == 1 and isinstance(item.get("name"), str) and item["name"].strip() != ""
            option = item.get("best_purchase_option")
            cents = _digits(option.get("final_price_in_cents")) if isinstance(option, dict) else None
            original, percent, ends = _sale_of(option, cents)
            found[appid] = StoreItem(
                appid=appid,
                name=item["name"].strip() if known else None,
                price_usd_cents=cents,
                price_original_usd_cents=original,
                price_discount_pct=percent,
                price_discount_ends_at=ends,
                header_path=_asset_path(_dict(item.get("assets")), "header") if with_assets else None,
            )
    return list(found.values())


class StoreDetails(NamedTuple):
    """What `GetItems` says about one game for the card (see models.GameDetails for the meaning of each field)."""

    appid: int
    short_description: str | None
    release_date: datetime.datetime | None
    windows: bool
    mac: bool
    linux: bool
    deck_category: int | None
    screenshots: tuple[str, ...]
    tag_ids: tuple[int, ...]
    # Where Steam says the game's cover images are (paths on Valve's asset host, best first): see `COVER_ASSET_KEYS`. Empty when Steam names none.
    cover_paths: tuple[str, ...] = ()
    developers: tuple[str, ...] = ()
    publishers: tuple[str, ...] = ()
    # {"label": Steam's verdict in English, "count": int, "percent": int | None}; None when nobody has reviewed the game.
    reviews: dict[str, Any] | None = None
    # {"single": bool, "multi": bool}; None when the answer lists no player categories, which is "not known" rather than "neither".
    players: dict[str, bool] | None = None


#: The `assets` entries of a `GetItems` item that are covers, best first: the tall library image, then the wide store header.
#: Newer games keep their images in a folder named by a hash (`steam/apps/ID/<hash>/library_600x900.jpg`),
#: so the old fixed address `steam/apps/ID/library_600x900.jpg` answers 404 for them (seen with app 3768760); only this answer says where their images really are.
#: UNVERIFIED shape (not recorded yet; run scripts/probe_game_details.py for one such game):
#: `assets.asset_url_format` is a path with the placeholder `${FILENAME}` and each key holds the file name to put there.
#: A shape that differs reads as "no cover paths", and the card then keeps the fixed addresses.
COVER_ASSET_KEYS = ("library_capsule", "header")
FILENAME_PLACEHOLDER = "${FILENAME}"


def _dict(value: Any) -> dict[str, Any]:
    """`value` if it is an object, else an empty one: a missing or odd part of Steam's answer reads as "nothing"."""
    return value if isinstance(value, dict) else {}


def _int_or_none(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _names(entries: Any) -> tuple[str, ...]:
    """The names in a `developers` / `publishers` list (`[{"name": ...}, ...]`), each once, in Steam's order."""
    names = [entry.get("name") for entry in (entries if isinstance(entries, list) else []) if isinstance(entry, dict)]
    return tuple(dict.fromkeys(name.strip() for name in names if isinstance(name, str) and name.strip()))


def _reviews_of(summary: dict[str, Any]) -> dict[str, Any] | None:
    """`reviews.summary_filtered` as the card shows it.

    Below a handful of reviews Steam gives no verdict (`review_score` 0) and the label is only a count ("7 user reviews"),
    so the percentage is dropped there: "100% of 2" would read as praise that Steam itself declines to give.
    """
    label, count = summary.get("review_score_label"), _int_or_none(summary.get("review_count"))
    if not isinstance(label, str) or not label.strip() or not count or count < 0:
        return None
    percent = _int_or_none(summary.get("percent_positive")) if _int_or_none(summary.get("review_score")) else None
    return {"label": label.strip(), "count": count, "percent": percent}


def _players_of(ids: Any) -> dict[str, bool] | None:
    found = {number for number in (_int_or_none(entry) for entry in (ids if isinstance(ids, list) else [])) if number is not None}
    return {"single": SINGLE_PLAYER_CATEGORY in found, "multi": bool(found & MULTIPLAYER_CATEGORIES)} if found else None


def parse_store_details(item: dict[str, Any]) -> StoreDetails | None:
    """One `store_items` entry as StoreDetails; None when Steam does not know the app (`success` is not 1).

    Every step is checked, because the shape is only known from recordings (scripts/probe_game_details.py, 2026-11-26):
    `basic_info.short_description`, `release.steam_release_date` (seconds),
    `platforms` (`windows`, `mac`, `steamos_linux`: present only when true; `steam_deck_compat_category`),
    `screenshots.all_ages_screenshots[].filename` (a path such as `steam/apps/ID/ss_x.jpg?t=123`) and `tags[]` (`tagid`, `weight`).
    The cover paths come from `assets` (see COVER_ASSET_KEYS; that part's shape is assumed, not recorded).
    `basic_info.developers[]` / `publishers[]` and `reviews.summary_filtered` were recorded by scripts/probe_game_info.py.
    A missing or odd part becomes "nothing" (None, False, an empty tuple), never an error.
    """
    appid = item.get("appid", item.get("id"))
    if item.get("success") != 1 or isinstance(appid, bool) or not isinstance(appid, int):
        return None
    basic, release, platforms = _dict(item.get("basic_info")), _dict(item.get("release")), _dict(item.get("platforms"))
    shots = _dict(item.get("screenshots")).get("all_ages_screenshots")
    raw_tags = item.get("tags")
    tags: list[Any] = raw_tags if isinstance(raw_tags, list) else []
    description = basic.get("short_description")
    assets = _dict(item.get("assets"))
    pattern = assets.get("asset_url_format")
    cover_paths = tuple(
        pattern.replace(FILENAME_PLACEHOLDER, assets[key])
        for key in COVER_ASSET_KEYS
        if isinstance(pattern, str) and FILENAME_PLACEHOLDER in pattern and isinstance(assets.get(key), str) and assets[key]
    )
    ranked = sorted((tag for tag in tags if isinstance(tag, dict) and _int_or_none(tag.get("tagid")) is not None), key=lambda tag: -(_int_or_none(tag.get("weight")) or 0))
    return StoreDetails(
        appid=appid,
        short_description=description.strip() or None if isinstance(description, str) else None,
        release_date=_from_steam_seconds(release.get("steam_release_date")),
        windows=platforms.get("windows") is True,
        mac=platforms.get("mac") is True,
        linux=platforms.get("steamos_linux") is True,
        deck_category=_int_or_none(platforms.get("steam_deck_compat_category")),
        screenshots=tuple(shot["filename"] for shot in (shots if isinstance(shots, list) else []) if isinstance(shot, dict) and isinstance(shot.get("filename"), str)),
        tag_ids=tuple(tag["tagid"] for tag in ranked[:TAGS_PER_GAME]),
        cover_paths=cover_paths,
        developers=_names(basic.get("developers")),
        publishers=_names(basic.get("publishers")),
        reviews=_reviews_of(_dict(_dict(item.get("reviews")).get("summary_filtered"))),
        players=_players_of(_dict(item.get("categories")).get("supported_player_categoryids")),
    )


async def get_store_details(appid: int) -> StoreDetails | None:
    """The card's data for one game, from one `GetItems` request (no key needed); None when the store does not know the app.

    Only the flags the card reads are asked for (the request is a subset of the recorded all-flags request, each flag having answered on its own).
    Raises SteamUnavailableError / SteamRequestError like get_owned_games.
    """
    request = {
        "ids": [{"appid": appid}],
        "context": {"language": "english", "country_code": STORE_COUNTRY},
        "data_request": {"include_basic_info": True, "include_release": True, "include_platforms": True, "include_screenshots": True, "include_assets": True, "include_reviews": True, "include_tag_count": TAGS_PER_GAME},
    }
    body, _headers = await _get_json(GET_STORE_ITEMS_URL, {"input_json": json.dumps(request)})
    for item in _inner(body, "store_items"):
        if isinstance(item, dict):
            details = parse_store_details(item)
            if details is not None and details.appid == appid:
                return details
    return None


#: The most add-ons whose names are looked up for one game (the rest are only counted): a few games have hundreds,
#: and the list is a pop-up, not a catalogue; it also bounds the Steam calls one card can cost.
MAX_DLC_LISTED = 50


def _appid_of(value: Any) -> int | None:
    """An app id as Steam writes it in `appdetails`: a number, or (for `fullgame.appid`) the same number as a string of digits."""
    if isinstance(value, str) and value.isascii() and value.isdigit():
        value = int(value)
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _metacritic_address(value: Any) -> str | None:
    """The game's Metacritic page as Steam gives it, or None for anything that is not an https address on metacritic.com.
    The answer is data, not trusted: the page puts this into a link, so only the one site is accepted (and no whitespace or control characters, which a URL never has)."""
    if not isinstance(value, str) or len(value) > METACRITIC_URL_MAX or not value.startswith(METACRITIC_URL_PREFIX):
        return None
    return value if value.isascii() and value.isprintable() and " " not in value else None


def parse_store_page(data: dict[str, Any]) -> dict[str, Any]:
    """The `data` object of one `appdetails` answer as the things the card adds from it.
    The dict is not stored as it is: the router replaces `dlc_ids` with `dlc`, the add-ons' names (routers/game_details.py), see models.GameDetails.info.

    Steam leaves a key out when it has nothing: a game with no Metacritic score (most small ones) has no `metacritic` at all, which is None here, not 0.
    `metacritic_url` is the game's Metacritic page (only when a score is kept, and only a metacritic.com address, see `_metacritic_address`).
    `dlc` lists a game's add-ons (ids only; `dlc_count` is all of them, `dlc_ids` the first MAX_DLC_LISTED);
    on an add-on, `fullgame` names the game it belongs to (`dlc_of`) and gives its id (`dlc_of_appid`).
    """
    critic = _dict(data.get("metacritic"))
    score = _int_or_none(critic.get("score"))
    dlc = data.get("dlc")
    ids = list(dict.fromkeys(found for found in (_appid_of(entry) for entry in dlc) if found is not None)) if isinstance(dlc, list) else []
    parent = _dict(data.get("fullgame")).get("name")
    rating = _dict(_dict(data.get("ratings")).get("pegi")).get("rating")
    return {
        "metacritic": score if score is not None and 0 < score <= 100 else None,
        "metacritic_url": _metacritic_address(critic.get("url")) if score is not None and 0 < score <= 100 else None,
        "dlc_count": len(ids),
        "dlc_ids": ids[:MAX_DLC_LISTED],
        "dlc_of": parent.strip() or None if isinstance(parent, str) else None,
        "dlc_of_appid": _appid_of(_dict(data.get("fullgame")).get("appid")),
        "pegi": rating if isinstance(rating, str) and rating in PEGI_RATINGS else None,
    }


async def get_store_page(appid: int) -> dict[str, Any] | None:
    """`parse_store_page` of the store's answer for one game, or None when it could not be had (any failure, or `success` false).

    Best effort like get_protondb_tier, and for the same reason: the card must open without it.
    So nothing here raises.
    """
    try:
        async with httpx.AsyncClient(timeout=STEAM_TIMEOUT) as client:
            response = await client.get(STORE_PAGE_URL, params={"appids": appid, "l": "english", "cc": STORE_COUNTRY.lower()})
            response.raise_for_status()
        answer = _dict(_dict(response.json()).get(str(appid)))
    except (httpx.HTTPError, ValueError):
        return None
    data = answer.get("data")
    return parse_store_page(data) if answer.get("success") is True and isinstance(data, dict) else None


async def get_tag_names() -> dict[int, str]:
    """Every Steam tag id with its English name (one request, about 450 tags); an entry that is not an id with a non-empty name is skipped."""
    body, _headers = await _get_json(GET_TAG_LIST_URL, {"language": "english"})
    names: dict[int, str] = {}
    for tag in _inner_tags(body):
        tagid, name = _int_or_none(tag.get("tagid")), tag.get("name")
        if tagid is not None and isinstance(name, str) and name.strip():
            names[tagid] = name.strip()
    return names


def _inner_tags(body: Any) -> list[dict[str, Any]]:
    response = body.get("response") if isinstance(body, dict) else None
    tags = response.get("tags") if isinstance(response, dict) else None
    return [tag for tag in tags if isinstance(tag, dict)] if isinstance(tags, list) else []


async def get_protondb_tier(appid: int) -> str | None:
    """ProtonDB's current tier for the game, or None: no report (404), an unknown word, or any failure.

    Best effort on purpose: ProtonDB is a community site without an API promise, and a card must open without it.
    So nothing here raises; the caller cannot tell "no reports" from "could not ask", and the card says only "no ProtonDB data" for both.
    """
    try:
        async with httpx.AsyncClient(timeout=STEAM_TIMEOUT) as client:
            response = await client.get(PROTONDB_SUMMARY_URL.format(appid=appid))
            response.raise_for_status()
        tier = response.json().get("tier")
    except (httpx.HTTPError, ValueError, AttributeError):
        return None
    return tier if tier in PROTONDB_TIERS else None