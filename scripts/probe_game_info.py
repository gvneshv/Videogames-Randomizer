"""Look at what the sources for the game card's INFO SECTION really answer, before any of it is written (docs/ROADMAP.md, "Info section on the game card").

    poetry run python -m scripts.probe_game_info
    poetry run python -m scripts.probe_game_info --key YOUR_STEAM_API_KEY --appids 620 1245620 2778580 <a small game you own>

Why this exists (the same reason as scripts/probe_game_details.py): the section should show the Steam review summary, the PEGI rating, the Metacritic score,
developer and publisher, DLC and franchise, and link to pages elsewhere that really exist.
Which request carries which of these, under what name, and what "this game has none" looks like, is not something to guess.
Paste the whole output back; it decides the design.

What it asks (plain GET requests, nothing is written anywhere, a pause between requests):

1. `IStoreBrowseService/GetItems`, the call the app already makes, with the flags that might carry these fields, once for all the app ids.
2. The same call once per country, for the age rating only: ratings depend on the country (ESRB in one, PEGI in another), and the app asks with US.
3. `IUserReviewsService/GetAppReviews`, Valve's review totals, without a key and (with `--key`) with it,
   plus the deprecated `store.steampowered.com/appreviews` address once, to compare.
   Only the totals are printed.
   The reviews themselves and their authors are other people's data and never reach the output.
4. The public store's `appdetails` for each app id: Metacritic, ratings, developers, publishers, DLC list, "this is a DLC of".
5. The names of the first few DLCs, to see whether one request can name them.
6. PCGamingWiki's "find by Steam app id" redirect: where it sends each app id, to see whether "no such page" can be told apart from a real one.

SteamDB is not asked: its FAQ says it has no API, and the link to it needs no lookup.

The default app ids are a spread on purpose (from memory, so check the names in the output): a game in a series with a Metacritic score (Portal 2),
a big game with DLC (Elden Ring), one of its DLCs, an indie (Hollow Knight), a free game (Counter-Strike 2), and an id that no game has.
Add a small or obscure game from your own library: "no reviews", "no rating" and "no wiki page" are the answers that matter most.
"""

import argparse
import json
import sys
from typing import Any, TextIO

import httpx

from scripts.probe_game_details import Probe
from scripts.probe_wishlist import TIMEOUT

API_BASE = "https://api.steampowered.com"
STORE_BASE = "https://store.steampowered.com"
WIKI_BASE = "https://www.pcgamingwiki.com"

DEFAULT_APPIDS = (620, 1245620, 2778580, 367520, 730, 999999999)
#: The app asks with US; the others show what a European rating looks like and whether it differs between European countries.
DEFAULT_COUNTRIES = ("US", "GB", "DE", "PL", "UA")

#: GetItems `data_request` flags. `include_basic_info` is known from earlier probes; whether the others add anything is the question.
ITEM_FLAGS = ("include_basic_info", "include_release", "include_ratings", "include_reviews", "include_links", "include_included_items")
#: Parts of a GetItems item worth printing for this section.
ITEM_KEYS = ("appid", "success", "type", "name", "basic_info", "game_rating", "reviews", "links", "related_items", "included_items")
#: Parts of an appdetails answer worth printing; `dlc` is cut to DLC_SHOWN ids, with the full count beside it.
DETAIL_KEYS = ("type", "name", "required_age", "developers", "publishers", "metacritic", "ratings", "fullgame", "website", "recommendations", "dlc")
DLC_SHOWN = 5


def dump(value: Any) -> str:
    """JSON kept ASCII: the output gets redirected to a file on Windows, where a "TM" sign in a name can stop a script."""
    return json.dumps(value, indent=1, ensure_ascii=True, default=str)


def item_request(appids: list[int], flags: tuple[str, ...], country: str = "US") -> dict[str, str]:
    return {
        "input_json": json.dumps(
            {
                "ids": [{"appid": appid} for appid in appids],
                "context": {"language": "english", "country_code": country},
                "data_request": {flag: True for flag in flags},
            }
        )
    }


def items_of(body: Any) -> list[dict[str, Any]]:
    try:
        return [item for item in body["response"]["store_items"] if isinstance(item, dict)]
    except (TypeError, KeyError):
        return []


def review_request(appid: int, purchase_type: int) -> dict[str, str]:
    """Totals only (`num_per_page` 0), every language, positive and negative together: the score fields are documented for that case only.
    `purchase_type`: 0 = bought on Steam, 1 = however obtained."""
    request = {"appid": appid, "languages": ["all"], "review_type": 0, "purchase_type": purchase_type, "num_per_page": 0}
    return {"input_json": json.dumps(request)}


def say_review_totals(probe: Probe, body: Any) -> None:
    """The totals of a review answer, the names of its other parts, and how many reviews came along. Never a review itself."""
    if not isinstance(body, dict):
        return
    inner = body.get("response", body)
    if not isinstance(inner, dict):
        return
    probe.say(f"parts of the answer: {', '.join(sorted(inner)) or '(none)'}")
    probe.say(f"query_summary: {dump(inner.get('query_summary'))}")
    reviews = inner.get("reviews")
    probe.say(f"reviews sent along (not printed): {len(reviews) if isinstance(reviews, list) else 0}")


def say_redirect(probe: Probe, label: str, url: str) -> None:
    """Where an address sends us, without going there."""
    probe.say(f"\n=== {label}\nGET {url}")
    try:
        response = probe.client.get(url)
    except httpx.HTTPError as exc:
        probe.say(f"-> no answer: {type(exc).__name__}")
        return
    probe.say(f"-> HTTP {response.status_code}, Location: {response.headers.get('location', '(none)')}, {len(response.content)} bytes")


def run(appids: list[int], countries: list[str], key: str | None, pause: float, bases: dict[str, str], out: TextIO) -> None:
    with httpx.Client(timeout=TIMEOUT, follow_redirects=False) as client:
        probe = Probe(client, [key or ""], 3, pause, out)
        get_items = f"{bases['api']}/IStoreBrowseService/GetItems/v1/"
        get_reviews = f"{bases['api']}/IUserReviewsService/GetAppReviews/v1/"

        probe.say("##### 1. GetItems: what it carries for the info section")
        body = probe.get("GetItems, every app id", get_items, item_request(appids, ITEM_FLAGS), shape=False)
        for item in items_of(body):
            probe.say(f"\n--- app {item.get('appid', item.get('id'))}; keys: {', '.join(sorted(item))}")
            wanted = {name: item[name] for name in ITEM_KEYS if name in item}
            if isinstance(wanted.get("basic_info"), dict):
                wanted["basic_info"] = {name: value for name, value in wanted["basic_info"].items() if name != "short_description"}
            probe.say(dump(wanted))

        probe.say("\n##### 2. The age rating by country")
        for country in countries:
            body = probe.get(f"GetItems ratings, country {country}", get_items, item_request(appids, ("include_ratings",), country), shape=False)
            for item in items_of(body):
                probe.say(f"app {item.get('appid', item.get('id'))}: {json.dumps(item.get('game_rating'), default=str)}")

        probe.say("\n##### 3. Review totals")
        for appid in appids:
            say_review_totals(probe, probe.get(f"GetAppReviews, app {appid}, Steam purchases, no key", get_reviews, review_request(appid, 0), shape=False))
        first = appids[0]
        say_review_totals(probe, probe.get(f"GetAppReviews, app {first}, all purchases, no key", get_reviews, review_request(first, 1), shape=False))
        if key:
            say_review_totals(probe, probe.get(f"GetAppReviews, app {first}, with key", get_reviews, {**review_request(first, 0), "key": key}, shape=False))
        legacy = {"json": "1", "language": "all", "purchase_type": "steam", "num_per_page": "0"}
        say_review_totals(probe, probe.get(f"the deprecated appreviews address, app {first}", f"{bases['store']}/appreviews/{first}", legacy, shape=False))

        probe.say("\n##### 4. The public store's appdetails")
        dlcs: list[int] = []
        for appid in appids:
            body = probe.get(f"appdetails, app {appid}", f"{bases['store']}/api/appdetails", {"appids": str(appid), "l": "english", "cc": "us"}, shape=False)
            entry = body.get(str(appid)) if isinstance(body, dict) else None
            data = entry.get("data") if isinstance(entry, dict) else None
            if not isinstance(data, dict):
                probe.say(f"no data: {dump(entry)}")
                continue
            wanted = {name: data[name] for name in DETAIL_KEYS if name in data}
            if isinstance(wanted.get("dlc"), list):
                probe.say(f"dlc count: {len(wanted['dlc'])}")
                dlcs += [dlc for dlc in wanted["dlc"][:DLC_SHOWN] if isinstance(dlc, int)]
                wanted["dlc"] = wanted["dlc"][:DLC_SHOWN]
            probe.say(f"keys: {', '.join(sorted(data))}")
            probe.say(dump(wanted))

        probe.say("\n##### 5. Names of DLCs, in one request")
        if dlcs:
            body = probe.get("GetItems, the first DLCs found", get_items, item_request(dlcs, ("include_basic_info",)), shape=False)
            for item in items_of(body):
                probe.say(f"app {item.get('appid', item.get('id'))}: type={item.get('type')} success={item.get('success')} name={json.dumps(item.get('name'))}")
        else:
            probe.say("(no DLC ids found above)")

        probe.say("\n##### 6. PCGamingWiki: where the redirect leads")
        for appid in appids:
            say_redirect(probe, f"PCGamingWiki, app {appid}", f"{bases['wiki']}/api/appid.php?appid={appid}")
    probe.say("\nDone. Paste everything above this line back into the chat.")


def main(argv: list[str] | None = None, out: TextIO | None = None) -> int:
    parser = argparse.ArgumentParser(description="Show what the sources of the card's info section answer (see the module docstring).")
    parser.add_argument("--appids", type=int, nargs="+", default=list(DEFAULT_APPIDS), help="app ids to ask about; the first one gets the extra review requests")
    parser.add_argument("--countries", nargs="+", default=list(DEFAULT_COUNTRIES), help="store countries to ask the age rating for")
    parser.add_argument("--key", default=None, help="Steam Web API key (optional; never printed)")
    parser.add_argument("--pause", type=float, default=1.0, help="seconds between requests (default 1)")
    for flag, default in (("api", API_BASE), ("store", STORE_BASE), ("wiki", WIKI_BASE)):
        parser.add_argument(f"--{flag}-base", default=default, help=argparse.SUPPRESS)  # for the tests: a local server instead of the real ones
    args = parser.parse_args(argv)
    bases = {name: getattr(args, f"{name}_base") for name in ("api", "store", "wiki")}
    run(args.appids, args.countries, args.key or None, max(0.0, args.pause), bases, out or sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())