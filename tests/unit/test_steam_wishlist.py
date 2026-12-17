"""The wishlist half of the Steam client: `get_wishlist` and `get_store_items`.

The answers below are shaped like the real ones recorded by scripts/probe_wishlist.py on 2026-11-19 (field names, the `x-eresult` header, the price as a STRING of digits).
The network is replaced by a stub, so these never touch Steam.
"""

import asyncio
import datetime
import json
import logging
import traceback

import httpx
import pytest

from app.steam import client as steam_client
from app.steam.client import SteamRequestError, SteamUnavailableError, StoreItem, WishlistAccessError, WishlistEntry

SECRET = "TOP-SECRET-API-KEY-123"
STEAMID = "76561198000000000"


def stub_steam(monkeypatch, *, status=200, payload=None, headers=None, error=None, calls=None):
    """Every httpx.AsyncClient.get returns this response (or raises `error`); `calls` collects (url, params)."""

    async def fake_get(self, url, params=None, **kwargs):
        if calls is not None:
            calls.append((url, params))
        if error:
            raise error
        return httpx.Response(status, json=payload, headers=headers or {"x-eresult": "1"}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)


def wishlist(api_key="key"):
    return asyncio.run(steam_client.get_wishlist(STEAMID, api_key))


def items(appids, with_assets=False):
    return asyncio.run(steam_client.get_store_items(appids, with_assets))


# ---- get_wishlist ------------------------------------------------------------------------------------------------------------------


def test_the_recorded_answer_is_parsed_and_seconds_become_naive_utc(monkeypatch):
    stub_steam(monkeypatch, payload={"response": {"items": [{"appid": 17410, "priority": 0, "date_added": 1725033633}, {"appid": 269050, "priority": 3, "date_added": 1685632872}]}})

    assert wishlist() == [
        WishlistEntry(17410, 0, datetime.datetime(2024, 8, 30, 16, 0, 33)),
        WishlistEntry(269050, 3, datetime.datetime(2023, 6, 1, 15, 21, 12)),
    ]


def test_the_key_and_the_steamid_are_sent(monkeypatch):
    calls: list = []
    stub_steam(monkeypatch, payload={"response": {"items": []}}, calls=calls)
    wishlist(api_key=SECRET)
    url, params = calls[0]
    assert url == steam_client.GET_WISHLIST_URL and params == {"key": SECRET, "steamid": STEAMID}


def test_an_empty_wishlist_with_eresult_1_is_an_empty_list(monkeypatch):
    stub_steam(monkeypatch, payload={"response": {}})
    assert wishlist() == []


@pytest.mark.parametrize("eresult", ["15", "2", " 15 "])
def test_an_eresult_other_than_1_is_an_error_not_an_empty_list(monkeypatch, eresult):
    """The recorded keyless answer: HTTP 200 and an empty `response`, which looks exactly like an empty wishlist.
    Only the header says it was refused."""
    stub_steam(monkeypatch, payload={"response": {}}, headers={"x-eresult": eresult})
    with pytest.raises(WishlistAccessError) as caught:
        wishlist()
    assert caught.value.eresult == eresult.strip()


def test_a_missing_eresult_header_is_not_an_error(monkeypatch):
    stub_steam(monkeypatch, payload={"response": {"items": [{"appid": 5, "priority": 1, "date_added": 1700000000}]}}, headers={"content-type": "application/json"})
    assert [entry.appid for entry in wishlist()] == [5]


def test_damaged_entries_are_skipped_and_odd_values_become_defaults(monkeypatch):
    stub_steam(
        monkeypatch,
        payload={
            "response": {
                "items": [
                    {"appid": 1, "priority": "high", "date_added": "yesterday"},  # priority 0, no date
                    {"appid": "2"},  # not an integer
                    {"appid": True},  # a bool is not an app id
                    {"priority": 4},  # no appid
                    "junk",
                    {"appid": 1, "priority": 9, "date_added": 1700000000},  # repeated: the first one wins
                    {"appid": 3, "priority": 2, "date_added": 10**30},  # a date that cannot be one
                ]
            }
        },
    )

    assert wishlist() == [WishlistEntry(1, 0, None), WishlistEntry(3, 2, None)]


@pytest.mark.parametrize("payload", [[], {"response": []}, {"response": {"items": "x"}}, {"response": {"items": {}}}])
def test_an_unexpected_shape_is_an_empty_list_not_a_crash(monkeypatch, payload):
    stub_steam(monkeypatch, payload=payload)
    assert wishlist() == []


@pytest.mark.parametrize("status", [429, 500, 503])
def test_an_outage_is_unavailable(monkeypatch, status):
    stub_steam(monkeypatch, status=status, payload={})
    with pytest.raises(SteamUnavailableError):
        wishlist()


@pytest.mark.parametrize("error", [httpx.ConnectError("no network"), httpx.ReadTimeout("slow")])
def test_a_network_failure_is_unavailable(monkeypatch, error):
    stub_steam(monkeypatch, error=error)
    with pytest.raises(SteamUnavailableError):
        wishlist()


def test_a_bad_key_is_a_request_error_carrying_only_the_status(monkeypatch):
    stub_steam(monkeypatch, status=403, payload={})
    with pytest.raises(SteamRequestError) as caught:
        wishlist(api_key=SECRET)
    assert caught.value.status_code == 403


def test_a_body_that_is_not_json_is_an_outage(monkeypatch):
    async def fake_get(self, url, params=None, **kwargs):
        return httpx.Response(200, content=b"<html>maintenance</html>", headers={"x-eresult": "1"}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    with pytest.raises(SteamUnavailableError):
        wishlist()


def test_the_key_never_reaches_an_exception_message_a_traceback_or_a_log(monkeypatch, caplog):
    """httpx puts the whole URL, key included, into its own error text; every failure here is raised `from None`."""
    caplog.set_level(logging.DEBUG)
    failures: list[dict] = [{"status": 500, "payload": {}}, {"status": 403, "payload": {}}, {"error": httpx.ConnectError(f"https://x/?key={SECRET}")}]
    for kwargs in failures:
        stub_steam(monkeypatch, **kwargs)
        with pytest.raises(Exception) as caught:
            wishlist(api_key=SECRET)
        assert SECRET not in "".join(traceback.format_exception(caught.value))
        assert caught.value.__cause__ is None and caught.value.__suppress_context__
    stub_steam(monkeypatch, payload={"response": {}}, headers={"x-eresult": "15"})
    with pytest.raises(WishlistAccessError) as access:
        wishlist(api_key=SECRET)
    assert SECRET not in str(access.value) and SECRET not in caplog.text


# ---- get_store_items ---------------------------------------------------------------------------------------------------------------


def store_item(appid: int, name: str | None = "Portal 2", cents: str | None = "999", success: int = 1) -> dict:
    item = {"item_type": 0, "id": appid, "success": success, "visible": True, "appid": appid, "type": 0, "basic_info": {"short_description": "x"}}
    if name is not None:
        item["name"] = name
    if cents is not None:
        item["best_purchase_option"] = {"packageid": 7877, "final_price_in_cents": cents, "formatted_final_price": "$9.99"}
    return item


def test_names_and_prices_are_read_from_the_recorded_shape(monkeypatch):
    stub_steam(monkeypatch, payload={"response": {"store_items": [store_item(620)]}})
    assert items([620]) == [StoreItem(620, "Portal 2", 999)]


def test_the_request_is_the_one_that_was_recorded(monkeypatch):
    calls: list = []
    stub_steam(monkeypatch, payload={"response": {"store_items": []}}, calls=calls)
    items([620, 10])

    url, params = calls[0]
    assert url == steam_client.GET_STORE_ITEMS_URL and set(params) == {"input_json"}  # no key: the store answers without one
    assert json.loads(params["input_json"]) == {
        "ids": [{"appid": 620}, {"appid": 10}],
        "context": {"language": "english", "country_code": "US"},
        "data_request": {"include_basic_info": True},
    }


def test_assets_are_asked_for_only_on_request_and_give_the_headers_real_path(monkeypatch):
    """A recent add-on's header sits in a hash-named folder; the fixed address answers 404 (the case of 3765020)."""
    calls: list = []
    item = {**store_item(3765020, "A DLC", None), "assets": {"asset_url_format": "steam/apps/3765020/${FILENAME}?t=1", "header": "9f8e/header.jpg", "library_capsule": "x.jpg"}}
    stub_steam(monkeypatch, payload={"response": {"store_items": [item]}}, calls=calls)

    plain = items([3765020])
    with_assets = items([3765020], with_assets=True)

    assert plain[0].header_path is None  # not asked for, so not read
    assert with_assets[0].header_path == "steam/apps/3765020/9f8e/header.jpg?t=1"
    assert json.loads(calls[0][1]["input_json"])["data_request"] == {"include_basic_info": True}
    assert json.loads(calls[1][1]["input_json"])["data_request"] == {"include_basic_info": True, "include_assets": True}


@pytest.mark.parametrize("assets", [{}, {"asset_url_format": "no placeholder", "header": "h.jpg"}, {"asset_url_format": "a/${FILENAME}"}, {"asset_url_format": "a/${FILENAME}", "header": ""}, {"asset_url_format": 5, "header": "h"}])
def test_an_assets_answer_of_another_shape_is_no_path(monkeypatch, assets):
    stub_steam(monkeypatch, payload={"response": {"store_items": [{**store_item(7, "X", None), "assets": assets}]}})

    assert items([7], with_assets=True)[0].header_path is None


def test_a_long_list_is_asked_for_in_batches_and_each_appid_once(monkeypatch):
    calls: list = []
    stub_steam(monkeypatch, payload={"response": {"store_items": []}}, calls=calls)
    per_call = steam_client.STORE_ITEMS_PER_REQUEST

    items(list(range(1, 2 * per_call + 2)) + [1, 2])  # two more than a multiple, and two repeats

    sizes = [len(json.loads(params["input_json"])["ids"]) for _url, params in calls]
    assert sizes == [per_call, per_call, 1]


def test_nothing_to_ask_means_no_request(monkeypatch):
    calls: list = []
    stub_steam(monkeypatch, payload={}, calls=calls)
    assert items([]) == [] and calls == []


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        (store_item(1, cents=None), StoreItem(1, "Portal 2", None)),  # free, unreleased or not for sale: no purchase option
        (store_item(1, cents="free"), StoreItem(1, "Portal 2", None)),  # a string that is not digits
        (store_item(1, cents="0"), StoreItem(1, "Portal 2", 0)),
        (store_item(1, name=None, success=2, cents=None), StoreItem(1, None, None)),  # an app the store does not show
        (store_item(1, name="  ", cents=None), StoreItem(1, None, None)),
        (store_item(1, name=" Padded ", cents="100"), StoreItem(1, "Padded", 100)),
    ],
)
def test_odd_items_become_none_for_what_is_missing(monkeypatch, item, expected):
    stub_steam(monkeypatch, payload={"response": {"store_items": [item]}})
    assert items([1]) == [expected]


def test_damaged_items_are_skipped(monkeypatch):
    stub_steam(monkeypatch, payload={"response": {"store_items": ["x", {"name": "no id"}, {"appid": "7"}, {"id": 8, "success": 1, "name": "Only id"}]}})
    assert items([7, 8]) == [StoreItem(8, "Only id", None)]  # `id` stands in for a missing `appid`


def test_a_failed_batch_fails_the_whole_call(monkeypatch):
    stub_steam(monkeypatch, status=503, payload={})
    with pytest.raises(SteamUnavailableError):
        items([1])


# ---- the sale part of a price (recorded by scripts/probe_prices.py on 2026-12-12) ---------------------------------------------------


def option_with_sale(**changes) -> dict:
    """The shape the probe recorded for Hollow Knight on sale: 50% off, $14.99 -> $7.49, ending at Unix 1797271200."""
    option = {
        "final_price_in_cents": "749",
        "formatted_final_price": "$7.49",
        "formatted_original_price": "$14.99",
        "original_price_in_cents": "1499",
        "discount_pct": 50,
        "active_discounts": [{"discount_amount": "750", "discount_description": "#discount_desc_preset_weeklong", "discount_end_date": 1797271200}],
        "hide_discount_pct_for_compliance": False,
        "price_cannot_be_displayed_as_discount": False,
    }
    option.update(changes)
    return option


def read_sale(monkeypatch, option):
    item = store_item(367520, "Hollow Knight", None)
    item["best_purchase_option"] = option
    stub_steam(monkeypatch, payload={"response": {"store_items": [item]}})
    (result,) = items([367520])
    return result


def test_a_sale_is_read_from_the_recorded_shape(monkeypatch):
    result = read_sale(monkeypatch, option_with_sale())
    assert result.price_usd_cents == 749
    assert (result.price_original_usd_cents, result.price_discount_pct) == (1499, 50)
    assert result.price_discount_ends_at == datetime.datetime(2026, 12, 14, 18, 0)  # 1797271200 in naive UTC


def test_a_game_at_full_price_has_no_sale(monkeypatch):
    result = read_sale(monkeypatch, {"final_price_in_cents": "5999", "formatted_final_price": "$59.99", "hide_discount_pct_for_compliance": False})
    assert (result.price_usd_cents, result.price_original_usd_cents, result.price_discount_pct, result.price_discount_ends_at) == (5999, None, None, None)


@pytest.mark.parametrize(
    "changes",
    [
        {"hide_discount_pct_for_compliance": True},
        {"price_cannot_be_displayed_as_discount": True},
        {"discount_pct": 0},
        {"discount_pct": 100},
        {"discount_pct": True},
        {"discount_pct": "50"},
        {"original_price_in_cents": "749"},  # not above the final price: not a sale
        {"original_price_in_cents": 1499},  # not a string of digits
    ],
)
def test_a_sale_that_does_not_make_sense_counts_as_no_sale_but_keeps_the_price(monkeypatch, changes):
    result = read_sale(monkeypatch, option_with_sale(**changes))
    assert result.price_usd_cents == 749
    assert (result.price_original_usd_cents, result.price_discount_pct, result.price_discount_ends_at) == (None, None, None)


def test_the_earliest_end_of_several_discounts_is_the_sales_end(monkeypatch):
    discounts = [{"discount_end_date": 1797271200}, {"discount_end_date": 1797184800}, {"discount_end_date": "soon"}, "junk"]
    result = read_sale(monkeypatch, option_with_sale(active_discounts=discounts))
    assert result.price_discount_ends_at == datetime.datetime(2026, 12, 13, 18, 0)


def test_a_sale_without_an_end_date_is_kept_with_no_end(monkeypatch):
    result = read_sale(monkeypatch, option_with_sale(active_discounts=None))
    assert (result.price_discount_pct, result.price_discount_ends_at) == (50, None)
