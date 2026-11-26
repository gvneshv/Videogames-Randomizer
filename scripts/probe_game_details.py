"""Look at what the sources for the GAME CARD really answer, before any card code or table is written.

    poetry run python -m scripts.probe_game_details
    poetry run python -m scripts.probe_game_details --appids 962130 620 --ddd-key YOUR_DOESTHEDOGDIE_KEY

Why this exists (the same reason as scripts/probe_wishlist.py): the card wants a description, screenshots, tags, platforms,
the Steam Deck rating, the ProtonDB tier and, later, content warnings, and the answers of those services are barely documented.
Everything in the planned `game_details` table and its client would be a guess, so this script asks each service once and PRINTS THE ANSWERS.
Paste the output back and the real field names and shapes decide the design.

What it does, in order (plain GET/HEAD requests, nothing is written anywhere, a pause between requests keeps it polite):

1. `IStoreBrowseService/GetItems` for the first app id, once with EVERY data flag we can think of, and then one flag at a time.
   The flag names are our recollection and are NOT verified: that is what the second part shows (a refused or ignored flag is a result too).
   This is the endpoint the app already uses (client.get_store_items), so if it can carry the card's data no new service is needed.
2. The public store's `appdetails` (everything, not filtered) for the same app id: the community-documented alternative.
3. Valve's Steam Deck compatibility report for each app id (an address we know only from the community, so it may be wrong: then you see how).
4. ProtonDB's summary for each app id (unofficial, no key).
5. The cover pictures on Valve's image host: which file names exist for each app id (status, type, size), because a card can only show a cover that exists.
6. Only with `--ddd-key`: DoesTheDogDie.
   A search for the first app id's game name, then that item's details, then every part of the answer that mentions spiders or snakes,
   printed in full, so you can see whether the yes/no votes are in the API and what they look like.
   It prints the rate-limit headers too.
   Their free tier allows 30 requests a minute, and this makes about 3.

For every JSON answer you get the HTTP status, the content type and the SHAPE: every key with its type, and the first few items of every list (`--items`).
A long answer is therefore never dumped. Your keys are never printed: each is replaced by `<key>` in every printed address and in echoed text.
App ids are public.
The defaults are a spread on purpose: a game that is known for spiders, a classic, a small indie, a big Deck-verified one,
and an id that does not exist (to see what "nothing" looks like).
"""

import argparse
import json
import sys
import time
from typing import Any, TextIO

import httpx

from scripts.probe_wishlist import RAW_LIMIT, TIMEOUT, describe, redact

API_BASE = "https://api.steampowered.com"
STORE_BASE = "https://store.steampowered.com"
CDN_BASE = "https://cdn.cloudflare.steamstatic.com"
DDD_BASE = "https://www.doesthedogdie.com/api/v3"
PROTONDB_BASE = "https://www.protondb.com"

#: Grounded (spiders), Portal 2, Hollow Knight, Elden Ring, and an id that no game has.
DEFAULT_APPIDS = (962130, 620, 367520, 1245620, 999999999)

#: The GetItems `data_request` flags we recall.
# NOT verified, see the module docstring.
# `include_tag_count` takes a number, the rest are booleans.
ITEM_FLAGS = (
    "include_basic_info", "include_assets", "include_release", "include_platforms", "include_all_purchase_options",
    "include_screenshots", "include_trailers", "include_ratings", "include_tag_count", "include_reviews",
    "include_supported_languages", "include_full_description", "include_included_items", "include_assets_without_overrides", "include_links",
)

#: File names tried on the image host for every app id.
COVER_FILES = ("library_600x900.jpg", "library_600x900_2x.jpg", "header.jpg", "library_hero.jpg", "capsule_616x353.jpg")

#: Words that mark a content warning we care about, for the DoesTheDogDie part.
CREATURE_WORDS = ("spider", "snake")


def flag_value(flag: str) -> Any:
    return 25 if flag == "include_tag_count" else True


def item_request(appids: list[int], flags: tuple[str, ...]) -> str:
    return json.dumps(
        {
            "ids": [{"appid": appid} for appid in appids],
            "context": {"language": "english", "country_code": "US"},
            "data_request": {flag: flag_value(flag) for flag in flags},
        }
    )


def find_mentions(value: Any, words: tuple[str, ...], parent: Any = None) -> list[Any]:
    """Every object inside `value` that has a text value containing one of `words` (case-insensitive), whole.

    The votes may sit NEXT to the object that holds the name (`{"topic": {"name": "spiders"}, "yes": 12}`), so when the object with the text has no number in it,
    its parent object is returned instead (one level up only, so the whole answer is never returned for a hit near the top)."""
    found: list[Any] = []
    if isinstance(value, dict):
        if any(isinstance(inner, str) and any(word in inner.lower() for word in words) for inner in value.values()):
            has_number = any(isinstance(inner, (int, float)) and not isinstance(inner, bool) for inner in value.values())
            found.append(value if has_number or not isinstance(parent, dict) else parent)
        for inner in value.values():
            if isinstance(inner, (dict, list)):
                found.extend(find_mentions(inner, words, value))
    elif isinstance(value, list):
        for inner in value:
            found.extend(find_mentions(inner, words, parent))
    return found


class Probe:
    """One run: a client, the secrets to hide, where to print, and the pause between requests."""

    def __init__(self, client: httpx.Client, secrets: list[str], items: int, pause: float, out: TextIO):
        self.client = client
        self.secrets = [secret for secret in secrets if secret]
        self.items = items
        self.pause = pause
        self.out = out

    def hide(self, text: str) -> str:
        for secret in self.secrets:
            text = redact(text, secret)
        return text

    def say(self, text: str = "") -> None:
        print(self.hide(text), file=self.out)

    def get(self, label: str, url: str, params: dict[str, str] | None = None, headers: dict[str, str] | None = None, method: str = "GET", shape: bool = True) -> Any:
        """Ask once and print what came back; returns the parsed JSON (or None).
        Never raises on a bad answer: a refusal is a result too.
        `shape=False` still prints the status line but not the shape (for a request made only to read one value out of it)."""
        time.sleep(self.pause)
        shown = str(httpx.URL(url, params=params or {}))
        self.say(f"\n=== {label}\n{method} {shown}")
        try:
            response = self.client.request(method, url, params=params, headers=headers)
        except httpx.HTTPError as exc:
            self.say(f"-> no answer: {type(exc).__name__}")  # not str(exc): it can hold the address, key included
            return None
        self.say(f"-> HTTP {response.status_code}, content-type {response.headers.get('content-type', '?')}, {response.headers.get('content-length', len(response.content))} bytes")
        for name, value in response.headers.items():
            if name.lower().startswith(("x-ratelimit", "retry-after", "x-eresult", "x-error_message")):
                self.say(f"-> {name}: {value}")
        if method == "HEAD":
            return None
        try:
            body = response.json()
        except ValueError:
            self.say(f"-> not JSON. Start of the body:\n{response.text[:RAW_LIMIT]}")
            return None
        if response.status_code >= 400:
            self.say(f"-> the refusal says: {response.text[:RAW_LIMIT]}")  # an error code is worth reading, and `shape=False` would otherwise hide it
        if shape:
            self.say("-> JSON shape:")
            self.say(describe(body, self.items, 1))
        return body


def run(appids: list[int], ddd_key: str | None, items: int, pause: float, bases: dict[str, str], out: TextIO) -> None:
    with httpx.Client(timeout=TIMEOUT, follow_redirects=False) as client:
        probe = Probe(client, [ddd_key or ""], items, pause, out)
        first = appids[0]

        probe.say("##### 1. GetItems: every flag at once, then one at a time")
        probe.get("GetItems, ALL flags, first app id", f"{bases['api']}/IStoreBrowseService/GetItems/v1/", {"input_json": item_request([first], ITEM_FLAGS)})
        probe.say("\n##### GetItems, one flag at a time (status, then the keys the first item has)")
        for flag in ITEM_FLAGS:
            time.sleep(pause)
            try:
                response = client.get(f"{bases['api']}/IStoreBrowseService/GetItems/v1/", params={"input_json": item_request([first], (flag,))})
                keys = ""
                try:
                    store_items = response.json().get("response", {}).get("store_items", [])
                    keys = ", ".join(sorted(store_items[0])) if store_items and isinstance(store_items[0], dict) else "no item"
                except (ValueError, AttributeError):
                    keys = "not JSON"
                probe.say(f"{flag}: HTTP {response.status_code}; first item keys: {keys}")
            except httpx.HTTPError as exc:
                probe.say(f"{flag}: no answer ({type(exc).__name__})")
        probe.get("GetItems, ALL flags, every app id in one request (does a batch answer the same?)", f"{bases['api']}/IStoreBrowseService/GetItems/v1/", {"input_json": item_request(appids, ITEM_FLAGS)})

        probe.say("\n##### 2. The public store's appdetails, everything")
        probe.get("appdetails, first app id", f"{bases['store']}/api/appdetails", {"appids": str(first), "l": "english", "cc": "us"})

        probe.say("\n##### 3. Steam Deck compatibility (the address is the community's, not Valve's documentation)")
        for appid in appids:
            probe.get(f"Deck report, app {appid}", f"{bases['store']}/saleaction/ajaxgetdeckappcompatibilityreport", {"nAppID": str(appid)})

        probe.say("\n##### 4. ProtonDB summary (unofficial)")
        for appid in appids:
            probe.get(f"ProtonDB, app {appid}", f"{bases['protondb']}/api/v1/reports/summaries/{appid}.json")

        probe.say("\n##### 5. Cover files on Valve's image host (HEAD: status, type, size)")
        for appid in appids:
            for name in COVER_FILES:
                probe.get(f"cover {appid}/{name}", f"{bases['cdn']}/steam/apps/{appid}/{name}", method="HEAD")

        if ddd_key:
            probe.say("\n##### 6. DoesTheDogDie")
            headers = {"X-API-KEY": ddd_key, "Accept": "application/json"}
            name = _first_name(probe, bases, first)
            search = probe.get(f"search for {name!r}", f"{bases['ddd']}/items", {"q": name}, headers) if name else None
            item_id = _first_id(search)
            if item_id is not None:
                detail = probe.get(f"item {item_id}", f"{bases['ddd']}/items/{item_id}", None, headers)
                probe.say(f"\n=== every part of the answer that mentions {', '.join(CREATURE_WORDS)} (whole, as sent)")
                mentions = find_mentions(detail, CREATURE_WORDS)
                probe.say(json.dumps(mentions[:10], indent=2, default=str)[:4000] if mentions else "(none found in this answer)")
            else:
                probe.say("(no item id found in the search answer, so no item request)")
        else:
            probe.say("\n##### 6. DoesTheDogDie: skipped (give --ddd-key to include it)")
    probe.say("\nDone. Paste everything above this line back into the chat.")


def _first_name(probe: Probe, bases: dict[str, str], appid: int) -> str | None:
    """The game's name from the store, for the DoesTheDogDie search (this is a request of its own, shown like the rest)."""
    body = probe.get(f"name of app {appid} (for the search below)", f"{bases['api']}/IStoreBrowseService/GetItems/v1/", {"input_json": item_request([appid], ("include_basic_info",))}, shape=False)
    try:
        return body["response"]["store_items"][0]["name"]
    except (TypeError, KeyError, IndexError):
        return None


def _first_id(search: Any) -> Any:
    """The id of the first hit of a search answer, whatever the list is called: the first object with an `id` in the answer."""
    if isinstance(search, dict):
        for value in search.values():
            if isinstance(value, list) and value and isinstance(value[0], dict) and "id" in value[0]:
                return value[0]["id"]
        return search.get("id")
    if isinstance(search, list) and search and isinstance(search[0], dict):
        return search[0].get("id")
    return None


def main(argv: list[str] | None = None, out: TextIO | None = None) -> int:
    parser = argparse.ArgumentParser(description="Show what the game-card sources answer (see the module docstring).")
    parser.add_argument("--appids", type=int, nargs="+", default=list(DEFAULT_APPIDS), help="app ids to ask about; the first one gets the long requests")
    parser.add_argument("--ddd-key", default=None, help="DoesTheDogDie API key (optional; never printed)")
    parser.add_argument("--items", type=int, default=3, help="how many items of each list to show (default 3)")
    parser.add_argument("--pause", type=float, default=1.0, help="seconds between requests (default 1)")
    for flag, default in (("api", API_BASE), ("store", STORE_BASE), ("cdn", CDN_BASE), ("ddd", DDD_BASE), ("protondb", PROTONDB_BASE)):
        parser.add_argument(f"--{flag}-base", default=default, help=argparse.SUPPRESS)  # for the tests: a local server instead of the real ones
    args = parser.parse_args(argv)
    bases = {name: getattr(args, f"{name}_base") for name in ("api", "store", "cdn", "ddd", "protondb")}
    run(args.appids, args.ddd_key or None, max(1, args.items), max(0.0, args.pause), bases, out or sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())