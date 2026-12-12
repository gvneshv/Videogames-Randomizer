"""Look at what Steam really says about a game's PRICE and SALE, before any price code or column is written.

    poetry run python -m scripts.probe_prices
    poetry run python -m scripts.probe_prices --appids 1245620 367520 --country US

Why this exists (the same reason as scripts/probe_game_details.py): the wishlist shows `final_price_in_cents` as it was at the last wishlist sync,
which during a sale is the discounted price of that day, and nothing says it was a sale.
Showing "the original price and the sale percent" or "the price right now" needs fields we have only heard of (`original_price_in_cents`,
`discount_pct`, `active_discounts`, ...) and have never seen in a recorded answer,
so this script asks `IStoreBrowseService/GetItems` once with `include_all_purchase_options` and PRINTS THE `best_purchase_option`
(and the list of all purchase options) of each app id, as Steam sent it.
Paste the output back: the real field names and value types decide whether a column, a refresh on page open, or both, is the right design.

Plain GET requests, nothing is written anywhere, no key is needed.
The default ids are a spread on purpose: games that are often discounted, one that rarely is, a free game (what "no price" looks like) and an id that does not exist.
Run it on a day when some of them are on sale, and again on another day if you can:
the point is to see one field change between "full price" and "on sale".
"""

import argparse
import json
import sys
from typing import Any

import httpx

URL = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1"

#: Elden Ring, Hollow Knight, Portal 2 (often 90% off), Counter-Strike 2 (free), and an id that no game has.
DEFAULT_APPIDS = (1245620, 367520, 620, 730, 999999999)


def show(label: str, value: Any) -> None:
    print(f"--- {label}")
    print(json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--appids", type=int, nargs="+", default=list(DEFAULT_APPIDS))
    parser.add_argument("--country", default="US", help="the store country the prices are for (the app itself uses one fixed country)")
    args = parser.parse_args(argv)
    request = {
        "ids": [{"appid": appid} for appid in args.appids],
        "context": {"language": "english", "country_code": args.country},
        "data_request": {"include_basic_info": True, "include_all_purchase_options": True},
    }
    response = httpx.get(URL, params={"input_json": json.dumps(request)}, timeout=30)
    print(f"HTTP {response.status_code}, {response.headers.get('content-type')}")
    try:
        body = response.json()
    except ValueError:
        print("not JSON:", response.text[:300])
        return 1
    items = (body.get("response") or {}).get("store_items") or []
    for item in items:
        if not isinstance(item, dict):
            continue
        show(f"app {item.get('appid', item.get('id'))}: success={item.get('success')} name={item.get('name')!r}", {
            "best_purchase_option": item.get("best_purchase_option"),
            "purchase_options": item.get("purchase_options"),
            "is_free": item.get("is_free"),
        })
    if not items:
        show("whole answer (no store_items)", body)
    return 0


if __name__ == "__main__":
    sys.exit(main())
