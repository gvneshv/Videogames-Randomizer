"""Look at what Steam really answers for the wishlist, before any wishlist code is written.

    poetry run python -m scripts.probe_wishlist --steamid 7656119XXXXXXXXXX
    poetry run python -m scripts.probe_wishlist --steamid 7656119XXXXXXXXXX --key YOUR_STEAM_API_KEY --appid 620

Why this exists: the wishlist endpoints are barely documented.
As far as we know `IWishlistService/GetWishlist` answers with `appid`, `priority` and `date_added` and works with a SteamID alone,
and `IStoreBrowseService/GetItems` (names, covers, prices) is not documented at all.
Building a table and a client on that would mean building on guesses, so this script asks Steam the questions once and PRINTS THE ANSWERS.
Paste the output back and the real shapes (field names, types, what an empty or private wishlist looks like) decide the design.

What it does, in order (every request is a plain GET, nothing is written anywhere):

1. `GetWishlist` without a key, then with the key if you gave one. Compares "works with only a SteamID" against "needs the key".
2. `GetWishlistItemCount`, the same two ways.
3. `GetItems` for one app id (`--appid`), the same two ways, to see which fields name a game and give its cover and price.
4. The public store's `appdetails` for the same app id: a documented-by-the-community fallback if `GetItems` turns out to need a key or a special request.

For every answer you get the HTTP status, the content type, and a SHAPE of the JSON: every key with its type, and the first few items of every list.
A long wishlist is therefore never dumped; `--items` says how many list items to show (default 3).

Your API key is never printed: it is replaced by `<key>` in every printed address, and error text carries only the exception's name.
Your SteamID is printed (it is public by design). Edit it out of the pasted text if you would rather not share it.

A friends-only profile may answer a SteamID-only request with an empty or an error answer; that is exactly the kind of thing this run is meant to show.
"""

import argparse
import json
import sys
from typing import Any, TextIO

import httpx

#: Same deadline idea as app/steam/client.py: a probe that hangs forever is useless.
TIMEOUT = 15.0

API_BASE = "https://api.steampowered.com"
STORE_BASE = "https://store.steampowered.com"

#: Longest piece of a raw (non-JSON) answer that is printed.
RAW_LIMIT = 400


def describe(value: Any, items: int, depth: int = 0) -> str:
    """The shape of a JSON value as indented text: keys with their types, and the first `items` entries of each list.

    Values of scalars are shown (they are short: ids, counts, timestamps, short strings are cut at 80 characters),
    because "is `date_added` seconds or milliseconds" can only be read from a value.
    """
    pad = "  " * depth
    if isinstance(value, dict):
        if not value:
            return f"{pad}{{}} (empty object)"
        lines = [f"{pad}object with {len(value)} key(s):"]
        for key, inner in value.items():
            if isinstance(inner, (dict, list)):
                lines.append(f"{pad}  {key!r}:")
                lines.append(describe(inner, items, depth + 2))
            else:
                lines.append(f"{pad}  {key!r}: {scalar(inner)}")
        return "\n".join(lines)
    if isinstance(value, list):
        if not value:
            return f"{pad}[] (empty list)"
        lines = [f"{pad}list of {len(value)} item(s), first {min(items, len(value))}:"]
        for index, inner in enumerate(value[:items]):
            lines.append(f"{pad}  [{index}]")
            lines.append(describe(inner, items, depth + 2))
        return "\n".join(lines)
    return f"{pad}{scalar(value)}"


def scalar(value: Any) -> str:
    """One scalar with its JSON type name, e.g. `int 1700000000` or `str 'Half-Life'`."""
    kind = {bool: "bool", int: "int", float: "float", str: "str", type(None): "null"}.get(type(value), type(value).__name__)
    text = repr(value)
    return f"{kind} {text if len(text) <= 80 else text[:77] + '...'}"


def redact(text: str, key: str | None) -> str:
    """`text` without the API key, wherever it appears (also percent-encoded, as httpx writes it)."""
    if not key:
        return text
    return text.replace(key, "<key>")


def probe(client: httpx.Client, label: str, url: str, params: dict[str, str], key: str | None, items: int, out: TextIO) -> None:
    """Ask for `url` once and print what came back. Never raises on a bad answer: a refusal is a result too."""
    shown = redact(str(httpx.URL(url, params=params)), key)
    print(f"\n=== {label}\nGET {shown}", file=out)
    try:
        response = client.get(url, params=params)
    except httpx.HTTPError as exc:
        print(f"-> no answer: {type(exc).__name__}", file=out)  # not str(exc): it can hold the address, key included
        return
    print(f"-> HTTP {response.status_code}, content-type {response.headers.get('content-type', '?')}, {len(response.content)} bytes", file=out)
    for header in ("x-eresult", "x-error_message"):
        if header in response.headers:
            print(f"-> {header}: {redact(response.headers[header], key)}", file=out)
    try:
        body = response.json()
    except ValueError:
        print(f"-> not JSON. Start of the body:\n{redact(response.text[:RAW_LIMIT], key)}", file=out)
        return
    print("-> JSON shape:", file=out)
    print(describe(body, items, 1), file=out)


def run(steamid: str, key: str | None, appid: int, items: int, api_base: str, store_base: str, out: TextIO) -> None:
    """The whole probe.
    Every request that CAN take a key is made without it first, and again with it when there is one."""
    item_request = json.dumps(
        {"ids": [{"appid": appid}], "context": {"language": "english", "country_code": "US"}, "data_request": {"include_basic_info": True}}
    )
    requests: list[tuple[str, str, dict[str, str]]] = [
        ("GetWishlist", f"{api_base}/IWishlistService/GetWishlist/v1/", {"steamid": steamid}),
        ("GetWishlistItemCount", f"{api_base}/IWishlistService/GetWishlistItemCount/v1/", {"steamid": steamid}),
        ("GetItems (store item data)", f"{api_base}/IStoreBrowseService/GetItems/v1/", {"input_json": item_request}),
    ]
    with httpx.Client(timeout=TIMEOUT, follow_redirects=False) as client:
        for label, url, params in requests:
            probe(client, f"{label}, no key", url, params, key, items, out)
            if key:
                probe(client, f"{label}, with key", url, {**params, "key": key}, key, items, out)
        probe(client, "store appdetails (public store, no key)", f"{store_base}/api/appdetails", {"appids": str(appid), "filters": "basic,price_overview"}, key, items, out)
    print("\nDone. Paste everything above this line back into the chat.", file=out)


def main(argv: list[str] | None = None, out: TextIO | None = None) -> int:
    parser = argparse.ArgumentParser(description="Show what Steam answers for the wishlist (see the module docstring).")
    parser.add_argument("--steamid", required=True, help="64-bit SteamID of the profile whose wishlist to ask for")
    parser.add_argument("--key", default=None, help="Steam Web API key (optional; never printed)")
    parser.add_argument("--appid", type=int, default=620, help="app id used for the game-information requests (default 620)")
    parser.add_argument("--items", type=int, default=3, help="how many items of each list to show (default 3)")
    parser.add_argument("--api-base", default=API_BASE, help=argparse.SUPPRESS)  # for the tests: a local server instead of Steam
    parser.add_argument("--store-base", default=STORE_BASE, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if not args.steamid.isdigit():
        parser.error("--steamid must be the numeric 64-bit SteamID")
    run(args.steamid, args.key or None, args.appid, max(1, args.items), args.api_base, args.store_base, out or sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())