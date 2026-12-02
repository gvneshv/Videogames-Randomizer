"""The card half of the Steam client: `parse_store_details`, `get_store_details`, `get_tag_names` and `get_protondb_tier`.

The answers are shaped like the real ones recorded by scripts/probe_game_details.py and scripts/probe_ddd.py
(`basic_info.short_description`, `release.steam_release_date`, `platforms` with a flag only when true,
`screenshots.all_ages_screenshots[].filename`, `tags[]`, `response.tags[]`).
The network is replaced by a stub, so these never touch Steam or ProtonDB.
"""

import asyncio
import datetime
import json

import httpx
import pytest

from app.steam import client as steam_client
from app.steam.client import SteamUnavailableError, parse_store_details

ITEM = {
    "success": 1, "appid": 962130, "name": "Grounded",
    "basic_info": {"short_description": "  The world is vast.  "},
    "release": {"steam_release_date": 1664297911},
    "platforms": {"windows": True, "steamos_linux": True, "steam_deck_compat_category": 3, "vr_support": {}},
    "screenshots": {"all_ages_screenshots": [{"filename": "steam/apps/962130/ss_a.jpg?t=1", "ordinal": 1}, {"filename": "steam/apps/962130/ss_b.jpg?t=1", "ordinal": 2}]},
    "tags": [{"tagid": 5, "weight": 10}, {"tagid": 7, "weight": 900}, {"tagid": 6, "weight": 300}],
}


def stub(monkeypatch, *, status=200, payload=None, error=None, calls=None):
    async def fake_get(self, url, params=None, **kwargs):
        if calls is not None:
            calls.append((url, params))
        if error:
            raise error
        return httpx.Response(status, json=payload, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)


def test_a_recorded_item_is_read_field_by_field():
    details = parse_store_details(ITEM)

    assert details is not None
    assert details.appid == 962130 and details.short_description == "The world is vast."
    assert details.release_date == datetime.datetime(2022, 9, 27, 16, 58, 31)
    assert (details.windows, details.mac, details.linux, details.deck_category) == (True, False, True, 3)
    assert details.screenshots == ("steam/apps/962130/ss_a.jpg?t=1", "steam/apps/962130/ss_b.jpg?t=1")
    assert details.tag_ids == (7, 6, 5)  # most-voted first, whatever order Steam listed them in


def test_each_platform_flag_is_read_from_its_own_key():
    mac_only = parse_store_details({**ITEM, "platforms": {"mac": True}})
    linux_only = parse_store_details({**ITEM, "platforms": {"steamos_linux": True}})
    windows_only = parse_store_details({**ITEM, "platforms": {"windows": True}})

    assert mac_only is not None and (mac_only.windows, mac_only.mac, mac_only.linux) == (False, True, False)
    assert linux_only is not None and (linux_only.windows, linux_only.mac, linux_only.linux) == (False, False, True)
    assert windows_only is not None and (windows_only.windows, windows_only.mac, windows_only.linux) == (True, False, False)


def test_tags_are_cut_to_the_most_voted_few():
    item = {**ITEM, "tags": [{"tagid": n, "weight": n} for n in range(1, 40)]}

    details = parse_store_details(item)

    assert details is not None and len(details.tag_ids) == steam_client.TAGS_PER_GAME and details.tag_ids[0] == 39


@pytest.mark.parametrize("item", [{"success": 2, "appid": 1}, {"success": 1}, {"success": 1, "appid": True}, {"appid": 1}])
def test_an_app_the_store_does_not_know_is_none(item):
    assert parse_store_details(item) is None


def test_missing_and_odd_parts_become_nothing_and_never_an_error():
    details = parse_store_details({"success": 1, "appid": 5, "basic_info": "x", "release": [], "platforms": {"windows": "yes", "steam_deck_compat_category": True},
                                   "screenshots": {"all_ages_screenshots": [{"filename": 3}, "x", {"ordinal": 1}]}, "tags": [{"tagid": "7"}, {"weight": 3}, "x"]})

    assert details is not None
    assert (details.short_description, details.release_date, details.windows, details.mac, details.linux, details.deck_category) == (None, None, False, False, False, None)
    assert details.screenshots == () and details.tag_ids == ()


def test_an_empty_description_is_none_not_an_empty_string():
    details = parse_store_details({**ITEM, "basic_info": {"short_description": "   "}})

    assert details is not None and details.short_description is None


def test_get_store_details_asks_for_exactly_the_flags_the_card_reads(monkeypatch):
    calls: list = []
    stub(monkeypatch, payload={"response": {"store_items": [ITEM]}}, calls=calls)

    details = asyncio.run(steam_client.get_store_details(962130))

    assert details is not None and details.appid == 962130
    url, params = calls[0]
    assert url == steam_client.GET_STORE_ITEMS_URL
    request = json.loads(params["input_json"])
    assert request["ids"] == [{"appid": 962130}] and request["context"] == {"language": "english", "country_code": "US"}
    assert request["data_request"] == {"include_basic_info": True, "include_release": True, "include_platforms": True, "include_screenshots": True, "include_assets": True, "include_tag_count": steam_client.TAGS_PER_GAME}


def test_an_answer_about_another_app_is_not_taken_for_this_one(monkeypatch):
    stub(monkeypatch, payload={"response": {"store_items": [{**ITEM, "appid": 1}]}})

    assert asyncio.run(steam_client.get_store_details(962130)) is None


def test_a_steam_outage_raises_for_the_caller_to_decide(monkeypatch):
    stub(monkeypatch, error=httpx.ConnectTimeout("slow"))

    with pytest.raises(SteamUnavailableError):
        asyncio.run(steam_client.get_store_details(1))


def test_tag_names_skip_entries_that_are_not_an_id_with_a_name(monkeypatch):
    stub(monkeypatch, payload={"response": {"tags": [{"tagid": 19, "name": " Action "}, {"tagid": 21, "name": ""}, {"tagid": "x", "name": "Bad"}, {"name": "No id"}, "junk"]}})

    assert asyncio.run(steam_client.get_tag_names()) == {19: "Action"}


@pytest.mark.parametrize(("status", "payload", "expected"), [(200, {"tier": "gold", "total": 3}, "gold"), (200, {"tier": "shiny"}, None), (404, {"x": 1}, None), (200, [1, 2], None), (200, {}, None)])
def test_protondb_gives_a_known_tier_or_none(monkeypatch, status, payload, expected):
    stub(monkeypatch, status=status, payload=payload)

    assert asyncio.run(steam_client.get_protondb_tier(620)) == expected


def test_protondb_never_raises_when_it_is_down(monkeypatch):
    stub(monkeypatch, error=httpx.ConnectError("down"))

    assert asyncio.run(steam_client.get_protondb_tier(620)) is None

ASSETS = {"asset_url_format": "steam/apps/3768760/${FILENAME}?t=1795703859", "library_capsule": "ef374e/library_600x900.jpg", "header": "ef374e/header.jpg", "main_capsule": "ef374e/capsule_616x353.jpg"}


def test_the_cover_paths_are_built_from_the_assets_pattern_best_first():
    """ASSUMED shape (not recorded yet): a path pattern with `${FILENAME}` and one file name per image.
    Only the two covers are taken, tall one first."""
    details = parse_store_details({**ITEM, "assets": ASSETS})

    assert details is not None
    assert details.cover_paths == ("steam/apps/3768760/ef374e/library_600x900.jpg?t=1795703859", "steam/apps/3768760/ef374e/header.jpg?t=1795703859")


@pytest.mark.parametrize("assets", [
    None, "x", {}, {"library_capsule": "a.jpg"},  # no pattern
    {"asset_url_format": "steam/apps/1/fixed.jpg", "library_capsule": "a.jpg"},  # a pattern without the placeholder
    {"asset_url_format": 5, "library_capsule": "a.jpg"}, {"asset_url_format": "p/${FILENAME}", "library_capsule": 7, "header": ""},
])
def test_an_assets_part_that_is_missing_or_odd_means_no_cover_paths_not_an_error(assets):
    details = parse_store_details({**ITEM, "assets": assets})

    assert details is not None and details.cover_paths == ()


def test_a_missing_header_name_still_gives_the_library_cover():
    details = parse_store_details({**ITEM, "assets": {"asset_url_format": "p/${FILENAME}", "library_capsule": "a/lib.jpg"}})

    assert details is not None and details.cover_paths == ("p/a/lib.jpg",)