"""Asking DoesTheDogDie (app/doesthedogdie/client.py): what is requested, how answers are read, and every way it can fail.
`httpx.AsyncClient.get` is stubbed: no network."""

import asyncio

import httpx
import pytest

from app.config import settings
from app.doesthedogdie import client


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setattr(settings, "doesthedogdie_api_key", "secret-key")
    client.reset_request_cap()
    yield
    client.reset_request_cap()


def stub(monkeypatch, answers, calls):
    """`answers` maps a path to (status, body) or to an exception to raise."""
    async def fake_get(self, url, params=None, headers=None, **kwargs):
        path = url.removeprefix(client.BASE_URL)
        calls.append((path, params, headers))
        answer = answers[path] if path in answers else answers[(path, tuple(sorted((params or {}).items())))]
        if isinstance(answer, Exception):
            raise answer
        status, body = answer
        return httpx.Response(status, json=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)


GAME = {"id": 2, "name": "Grounded", "releaseYear": 2020, "itemTypeId": 17}
ITEM = {"id": 2, "topicItemStats": [{"topicId": 165, "yesSum": 9, "noSum": 1}]}


def run(name="Grounded", year=2022):
    return asyncio.run(client.look_up(name, year))


def test_a_game_is_found_by_name_and_year_then_read_by_id(monkeypatch):
    calls = []
    stub(monkeypatch, {"/items": (200, [GAME]), "/items/2": (200, ITEM)}, calls)

    result = run()

    assert result.item_id == 2 and result.votes[165].yes == 9 and result.votes[214].yes == 0
    # one hit is not enough to stop: a plain query may list its duplicates, so there are two searches before the details
    assert [(path, params) for path, params, _ in calls] == [("/items", {"name": "Grounded", "releaseYear": "2022"}), ("/items", {"q": "Grounded"}), ("/items/2", None)]


def test_the_key_goes_in_the_header_and_nothing_about_a_person_is_sent(monkeypatch):
    calls = []
    stub(monkeypatch, {"/items": (200, [GAME]), "/items/2": (200, ITEM)}, calls)

    run()

    for _, params, headers in calls:
        assert headers["X-API-KEY"] == "secret-key"
        assert set(params or {}) <= {"name", "releaseYear", "q"}


def test_a_search_with_no_match_tries_a_plain_query_before_giving_up(monkeypatch):
    calls = []

    async def fake_get(self, url, params=None, headers=None, **kwargs):
        path = url.removeprefix(client.BASE_URL)
        calls.append((path, params))
        body = ITEM if path == "/items/2" else ([GAME] if "q" in (params or {}) else [])  # only the plain query finds it
        return httpx.Response(200, json=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)

    result = run()

    assert result.item_id == 2
    assert calls == [("/items", {"name": "Grounded", "releaseYear": "2022"}), ("/items", {"q": "Grounded"}), ("/items/2", None)]


def test_no_match_after_both_searches_is_an_answer_with_zero_votes_not_an_error(monkeypatch):
    calls = []
    stub(monkeypatch, {"/items": (200, [{"id": 8, "name": "Grounded", "releaseYear": 2020, "itemTypeId": 1}])}, calls)

    result = run()

    assert result.item_id is None
    assert {(vote.yes, vote.no) for vote in result.votes.values()} == {(0, 0)}
    assert len(calls) == 2  # two searches, no details request for a game that was not found


SKYRIM = {"id": 5, "name": "The Elder Scrolls V: Skyrim", "releaseYear": 2011, "itemTypeId": 17}
SKYRIM_ITEM = {"id": 5, "topicItemStats": [{"topicId": 165, "yesSum": 3, "noSum": 0}]}


def edition_world(monkeypatch, listed_as):
    """Their site lists the game as `listed_as` only: any search for another name finds nothing.
    Returns the calls made."""
    calls = []

    async def fake_get(self, url, params=None, headers=None, **kwargs):
        path = url.removeprefix(client.BASE_URL)
        calls.append((path, params))
        asked = (params or {}).get("name") or (params or {}).get("q")
        body = SKYRIM_ITEM if path == "/items/5" else ([{**SKYRIM, "name": listed_as}] if asked == listed_as else [])
        return httpx.Response(200, json=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    return calls


def test_a_game_listed_without_its_edition_is_found_by_the_shorter_name(monkeypatch):
    """Steam's "Skyrim Special Edition" (2016) is "Skyrim" (2011) on their site: the full name finds nothing, so the name without the edition is tried."""
    calls = edition_world(monkeypatch, "The Elder Scrolls V: Skyrim")

    result = run("The Elder Scrolls V: Skyrim Special Edition", 2016)

    assert result.item_id == 5 and result.votes[165].yes == 3
    asked = [(path, (params or {}).get("name") or (params or {}).get("q")) for path, params in calls]
    assert asked == [("/items", "The Elder Scrolls V: Skyrim Special Edition")] * 2 + [("/items", "The Elder Scrolls V: Skyrim")] * 2 + [("/items/5", None)]


def test_the_shorter_name_is_never_tried_when_the_full_name_was_found(monkeypatch):
    calls = edition_world(monkeypatch, "The Elder Scrolls V: Skyrim Special Edition")  # listed under the full name this time

    result = run("The Elder Scrolls V: Skyrim Special Edition", 2016)

    assert result.item_id == 5
    assert {(params or {}).get("name") or (params or {}).get("q") for path, params in calls if path == "/items"} == {"The Elder Scrolls V: Skyrim Special Edition"}


def test_neither_name_found_is_still_an_answer_with_zero_votes_and_costs_four_searches(monkeypatch):
    calls = edition_world(monkeypatch, "something else entirely")

    result = run("The Elder Scrolls V: Skyrim Special Edition", 2016)

    assert result.item_id is None and {(v.yes, v.no) for v in result.votes.values()} == {(0, 0)}
    assert len(calls) == 4 and all(path == "/items" for path, _ in calls)  # two per name, no details request


def test_a_name_without_an_edition_part_is_searched_only_under_its_own_name(monkeypatch):
    calls = edition_world(monkeypatch, "something else entirely")

    run("Grounded", 2022)

    assert len(calls) == 2


def test_a_game_listed_without_the_series_prefix_is_found_by_the_shorter_name(monkeypatch):
    calls = []
    medan = {"id": 5, "name": "Man of Medan", "releaseYear": 2019, "itemTypeId": 17}

    async def fake_get(self, url, params=None, headers=None, **kwargs):
        asked = (params or {}).get("name") or (params or {}).get("q")
        calls.append((url.removeprefix(client.BASE_URL), asked))
        body = SKYRIM_ITEM if url.endswith("/items/5") else ([medan] if asked == "Man of Medan" else [])
        return httpx.Response(200, json=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)

    result = run("The Dark Pictures Anthology: Man of Medan", 2019)

    assert result.item_id == 5
    assert calls == [("/items", "The Dark Pictures Anthology: Man of Medan")] * 2 + [("/items", "Man of Medan")] * 2 + [("/items/5", None)]


def test_the_signs_and_the_year_in_brackets_never_reach_their_search(monkeypatch):
    """"Call of Duty®: Modern Warfare®" (2023 on Steam, 2019 there: inside the ten years) is asked for as "Call of Duty: Modern Warfare"."""
    asked_names = []
    game = {"id": 5, "name": "Call of Duty Modern Warfare", "releaseYear": 2019, "itemTypeId": 17}

    async def fake_get(self, url, params=None, headers=None, **kwargs):
        asked = (params or {}).get("name") or (params or {}).get("q")
        if asked:
            asked_names.append(asked)
        body = SKYRIM_ITEM if url.endswith("/items/5") else ([game] if asked == "Call of Duty: Modern Warfare" else [])
        return httpx.Response(200, json=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)

    assert run("Call of Duty\u00ae: Modern Warfare\u00ae (2019)", 2023).item_id == 5
    assert set(asked_names) == {"Call of Duty: Modern Warfare"}


def test_a_name_of_nothing_but_signs_asks_nothing(monkeypatch):
    calls = []

    async def fake_get(self, url, params=None, headers=None, **kwargs):
        calls.append(url)
        raise AssertionError("no request expected")

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)

    assert run("\u2122\u00ae", 2020).item_id is None and not calls


def test_the_shorter_name_does_not_widen_the_match_a_game_of_another_decade_is_still_refused(monkeypatch):
    """The year rule is the guard against a wrong guess: a 1992 game of the shorter name is not the 2016 re-release."""
    calls = []

    async def fake_get(self, url, params=None, headers=None, **kwargs):
        calls.append(url)
        old = {"id": 9, "name": "Alone in the Dark", "releaseYear": 1992, "itemTypeId": 17}
        return httpx.Response(200, json=[old] if (params or {}).get("name") == "Alone in the Dark" or (params or {}).get("q") == "Alone in the Dark" else [], request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)

    assert run("Alone in the Dark: Definitive Edition", 2024).item_id is None


def test_duplicate_items_of_one_game_are_all_read_and_their_votes_added(monkeypatch):
    """Baldur's Gate 3 on their site: one item named "Baldur's Gate 3" and one "Baldur's Gate III", each with its own votes; the other game of that name is left alone."""
    calls = []
    hits = [{"id": 1, "name": "Baldur’s Gate 3", "releaseYear": 2023, "itemTypeId": 17}, {"id": 2, "name": "Baldur's Gate III", "releaseYear": 2020, "itemTypeId": 17},
            {"id": 3, "name": "Baldur's Gate 3", "releaseYear": 1998, "itemTypeId": 17}]
    item = lambda spiders: {"item": {"topicItemStats": [{"topicId": 165, "yesSum": spiders, "noSum": 0}]}}  # noqa: E731
    stub(monkeypatch, {"/items": (200, hits), "/items/1": (200, item(21)), "/items/2": (200, item(37)), "/items/3": (200, item(500))}, calls)

    result = run("Baldur's Gate 3", 2023)

    assert result.item_id == 1 and result.votes[165].yes == 58
    assert sorted(path for path, _, _ in calls if path != "/items") == ["/items/1", "/items/2"]  # the 1998 item is a different game


def test_a_failing_details_request_makes_the_whole_lookup_unavailable(monkeypatch):
    hits = [{"id": 1, "name": "Doom", "releaseYear": 2016, "itemTypeId": 17}, {"id": 2, "name": "Doom", "releaseYear": 2016, "itemTypeId": 17}]
    stub(monkeypatch, {"/items": (200, hits), "/items/1": (200, ITEM), "/items/2": (500, {})}, [])

    with pytest.raises(client.ContentFlagsUnavailable, match="500"):
        run("Doom", 2016)


def test_an_item_wrapped_in_item_and_a_search_wrapped_in_items_are_read(monkeypatch):
    stub(monkeypatch, {"/items": (200, {"items": [GAME]}), "/items/2": (200, {"item": ITEM})}, [])

    assert run().votes[165].yes == 9


def test_a_404_on_the_search_is_no_match(monkeypatch):
    stub(monkeypatch, {"/items": (404, {})}, [])

    assert run().item_id is None


@pytest.mark.parametrize("status", [401, 403, 429, 500, 503])
def test_other_statuses_are_unavailable_and_the_message_names_no_key(monkeypatch, status):
    stub(monkeypatch, {"/items": (status, {"error": "secret-key"})}, [])

    with pytest.raises(client.ContentFlagsUnavailable) as caught:
        run()

    assert str(status) in str(caught.value) and "secret-key" not in str(caught.value)


def test_a_network_error_is_unavailable(monkeypatch):
    stub(monkeypatch, {"/items": httpx.ConnectTimeout("slow")}, [])

    with pytest.raises(client.ContentFlagsUnavailable, match="network"):
        run()


def test_an_answer_that_is_not_json_is_unavailable(monkeypatch):
    async def fake_get(self, url, params=None, headers=None, **kwargs):
        return httpx.Response(200, content=b"<html>", request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)

    with pytest.raises(client.ContentFlagsUnavailable, match="JSON"):
        run()


def test_an_item_without_stats_is_unavailable_not_zero_votes(monkeypatch):
    stub(monkeypatch, {"/items": (200, [GAME]), "/items/2": (200, {"id": 2})}, [])

    with pytest.raises(client.ContentFlagsUnavailable, match="topicItemStats"):
        run()


def test_without_a_key_nothing_is_requested(monkeypatch):
    calls = []
    stub(monkeypatch, {}, calls)
    monkeypatch.setattr(settings, "doesthedogdie_api_key", "  ")

    assert client.enabled() is False
    with pytest.raises(client.ContentFlagsUnavailable, match="no API key"):
        run()
    assert calls == []


def test_the_local_cap_stops_requests_before_their_limit_is_reached(monkeypatch):
    calls = []
    stub(monkeypatch, {"/items": (200, [GAME]), "/items/2": (200, ITEM)}, calls)

    for _ in range(client.MAX_REQUESTS_PER_MINUTE // 3):  # three requests per lookup here
        run()
    made = len(calls)
    with pytest.raises(client.ContentFlagsUnavailable, match="cap"):
        run()
        run()

    assert made == client.MAX_REQUESTS_PER_MINUTE // 3 * 3
    assert len(calls) <= client.MAX_REQUESTS_PER_MINUTE
    assert client.MAX_REQUESTS_PER_MINUTE < 30  # their free tier


def test_the_cap_frees_up_as_time_passes(monkeypatch):
    for second in range(client.MAX_REQUESTS_PER_MINUTE):
        client._reserve_request(1000.0 + second * 0.1)
    with pytest.raises(client.ContentFlagsUnavailable):
        client._reserve_request(1002.0)

    client._reserve_request(1000.0 + client.WINDOW_SECONDS + 0.5)  # the first request is a minute old: one slot is free again