"""Asking DoesTheDogDie.com about one game: the only module that talks to them.

Their API v3 (the shapes were recorded by scripts/probe_ddd.py): `GET /items?name=..&releaseYear=..` lists matching items, `GET /items/{id}` carries `topicItemStats`,
and the key goes in the `X-API-KEY` header.
Only the game's name and release year leave our server, never anything about the person who pressed the button.

Their free tier allows 30 requests a minute and 5,000 a month.
We keep well under the minute figure ourselves (`MAX_REQUESTS_PER_MINUTE`, per process; a lookup is two to eight requests)
and answer "busy" instead of waiting when it is used up, so a burst of presses can never get the key blocked.
The monthly figure is not counted here: stored answers are reused for `logic.FLAGS_MAX_AGE_DAYS` days and one game costs at most eight requests (usually three),
so 5,000 requests are roughly a thousand different games a month (docs/ARCHITECTURE.md, section 9).
Everything that goes wrong (no key, network, a status other than 200, a body of the wrong shape, the local cap) is one exception, `ContentFlagsUnavailable`.
"""

import collections
import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import settings
from app.doesthedogdie import logic

logger = logging.getLogger(__name__)

BASE_URL = "https://www.doesthedogdie.com/api/v3"
TIMEOUT = httpx.Timeout(10.0, connect=5.0)
#: A little under their limit (30), so a second server process or a probe run by the owner at the same moment cannot push the key over it.
MAX_REQUESTS_PER_MINUTE = 24
WINDOW_SECONDS = 60.0

_recent: collections.deque[float] = collections.deque()  # when the last requests were made, per process


class ContentFlagsUnavailable(Exception):
    """DoesTheDogDie could not be asked right now (the reason is in the message, for the log; the page only says "try again later")."""


@dataclass(frozen=True)
class FlagResult:
    """The outcome of one lookup: `item_id` is None when no item matched, and `votes` holds a 0/0 entry for every topic in that case."""

    item_id: int | None
    votes: dict[int, logic.TopicVotes]


def enabled() -> bool:
    """The feature is on only when the operator set a key."""
    return bool(settings.doesthedogdie_api_key.strip())


def _reserve_request(now: float) -> None:
    while _recent and now - _recent[0] >= WINDOW_SECONDS:
        _recent.popleft()
    if len(_recent) >= MAX_REQUESTS_PER_MINUTE:
        raise ContentFlagsUnavailable("local request cap reached")
    _recent.append(now)


def reset_request_cap() -> None:
    """Forget the recent requests (tests only)."""
    _recent.clear()


async def _get(client: httpx.AsyncClient, path: str, params: dict[str, str] | None = None) -> Any:
    """One GET, parsed.
    A 404 is "nothing there" (None); any other failure raises `ContentFlagsUnavailable`.
    The key is never put in a message."""
    _reserve_request(time.monotonic())
    try:
        response = await client.get(f"{BASE_URL}{path}", params=params, headers={"X-API-KEY": settings.doesthedogdie_api_key.strip(), "Accept": "application/json"})
    except httpx.HTTPError as error:
        raise ContentFlagsUnavailable(f"network error ({type(error).__name__})") from None
    if response.status_code == 404:
        return None
    if response.status_code != 200:
        raise ContentFlagsUnavailable(f"HTTP {response.status_code}")
    try:
        return response.json()
    except ValueError:
        raise ContentFlagsUnavailable("the answer was not JSON") from None


def _hits(body: Any) -> list[Any]:
    """The items of a search answer: a bare list as documented, or an object holding one (as scripts/probe_ddd.py also accepts)."""
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        for key in ("items", "results"):
            if isinstance(body.get(key), list):
                return body[key]
    return []


def _stats(body: Any) -> Any:
    """`topicItemStats` of an item answer, which may sit at the top or inside an `item` wrapper."""
    if isinstance(body, dict):
        inner = body.get("item")
        for holder in (body, inner if isinstance(inner, dict) else {}):
            if "topicItemStats" in holder:
                return holder["topicItemStats"]
    return None


async def _search(client: httpx.AsyncClient, name: str, year: int | None) -> tuple[list[int], list[Any]]:
    """The item ids that are the game called `name`, and every hit seen on the way (for the log).
    The second search (a plain query) only runs when the first found fewer than two, to save requests: duplicates of one game are common there."""
    first = _hits(await _get(client, "/items", {"name": name, **({"releaseYear": str(year)} if year else {})}))
    item_ids = logic.pick_items(first, name, year)
    if len(item_ids) < 2:
        second = _hits(await _get(client, "/items", {"q": name}))
        return logic.pick_items(first + second, name, year), first + second
    return item_ids, first


async def look_up(name: str, year: int | None) -> FlagResult:
    """Find the game's items by name and year, read each one's votes and add them up. Raises `ContentFlagsUnavailable`.

    Duplicate items for one game are common there (see `logic.pick_items`), so up to `logic.MAX_ITEMS` matching ones are read.
    The name is cleaned first (`logic.searchable_name`: no "®" or "™", no year in brackets), because "Call of Duty®: Modern Warfare®" is not found by that spelling.
    Only when the name matches nothing, `logic.alternative_names` are searched in turn:
    without an "Edition" or "GOTY" part (Steam's "Skyrim Special Edition" is "Skyrim" there)
    and without a series prefix such as "The Dark Pictures Anthology:" ("Man of Medan" there).
    That is up to two more requests for each, and never happens for a name that was found.
    `FlagResult.item_id` is the nearest item's id; no match gives zero votes for every topic.
    """
    if not enabled():
        raise ContentFlagsUnavailable("no API key")
    name = logic.searchable_name(name)
    if not logic.normalise(name):  # nothing but signs: nothing to ask
        return FlagResult(None, {topic_id: logic.TopicVotes(0, 0) for topic_id in logic.ALL_TOPIC_IDS})
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False) as client:
        item_ids, seen = await _search(client, name, year)
        tried = [name]
        for other in logic.alternative_names(name) if not item_ids else []:
            tried.append(other)
            item_ids, more = await _search(client, other, year)
            seen += more
            if item_ids:
                break
        if not item_ids:
            logger.info("DoesTheDogDie: no item matched %s (%s); %d hit(s) seen: %s", " or ".join(repr(each) for each in tried), year, len(seen), _describe(seen))
            return FlagResult(None, {topic_id: logic.TopicVotes(0, 0) for topic_id in logic.ALL_TOPIC_IDS})
        found = []
        for item_id in item_ids:
            stats = _stats(await _get(client, f"/items/{item_id}"))
            if stats is not None:
                found.append(logic.votes_by_topic(stats))
    if not found:
        raise ContentFlagsUnavailable("the items had no topicItemStats")
    return FlagResult(item_ids[0], logic.merge_votes(found))


def _describe(hits: list[Any]) -> str:
    """The first few hits as `id/name/year/type`, for the log when nothing matched (no personal data: only what their search returned for a game's name)."""
    parts = [f"{hit.get('id')}/{hit.get('name')}/{hit.get('releaseYear')}/{hit.get('itemTypeId')}" for hit in hits[:6] if isinstance(hit, dict)]
    return "; ".join(parts) or "none"