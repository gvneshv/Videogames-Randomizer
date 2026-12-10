"""The second game-card probe (scripts/probe_ddd.py), run against a small local server instead of DoesTheDogDie and Steam.

What matters: it asks the questions the documentation leaves open (item types, topics, how a game is found, a Steam link field, tag names),
prints compact lines and not dumps, flags a field the documentation does not list, survives refusals and never prints the key.
The answers here are made up and say nothing about the real services.
"""

import http.server
import importlib.util
import io
import json
import pathlib
import threading
import urllib.parse

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("probe_ddd", ROOT / "scripts" / "probe_ddd.py")
assert _spec is not None and _spec.loader is not None
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)

KEY = "DDDKEY0123456789"
TOPICS = [
    {"id": 1, "name": "a dog dies", "keywords": "dog death"},
    {"id": 7, "name": "there are spiders", "keywords": "arachnids", "severityLevels": []},
    {"id": 8, "name": "a snake appears", "keywords": "serpent"},
]


class Fake(http.server.BaseHTTPRequestHandler):
    seen: list[tuple[str, dict]] = []

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        query = {key: values[0] for key, values in urllib.parse.parse_qs(url.query).items()}
        Fake.seen.append((url.path, query | {"_key": self.headers.get("X-API-KEY", "")}))
        if url.path.startswith("/ddd") and self.headers.get("X-API-KEY") != KEY:
            return self.reply(401, {"error": "invalid_api_key", "message": "the key was " + str(self.headers.get("X-API-KEY"))})
        if url.path == "/ddd/itemtypes":
            return self.reply(200, [{"id": 15, "name": "Movie", "slug": "movie", "verb": "watch"}, {"id": 17, "name": "Video Game", "slug": "video-games", "verb": "play"}])
        if url.path == "/ddd/topics":
            return self.reply(200, TOPICS)
        if url.path == "/ddd/items":
            if "Nothing" in (query.get("name"), query.get("q", "").split(" 2001")[0]):
                return self.reply(200, [])
            film = {"id": 1, "name": "Portal 2", "itemTypeName": "Movie", "itemTypeId": 15, "releaseYear": 2011}
            game = {"id": 2, "name": "Portal 2", "itemTypeName": "Video Game", "itemTypeId": 17, "releaseYear": 2011, "steamAppId": 620}
            return self.reply(200, [film, game])
        if url.path == "/ddd/items/2":
            stats = [{"topicId": 7, "topicName": "eight legged guests", "yesSum": 4, "noSum": 1, "numComments": 0, "severity": None}, {"topicId": 1, "topicName": "a dog dies", "yesSum": 0, "noSum": 9}]
            return self.reply(200, {"id": 2, "name": "Portal 2", "itemTypeName": "Video Game", "steamAppId": 620, "topicItemStats": stats})
        if url.path.endswith("/GetTagList/v1/"):
            return self.reply(200, {"response": {"tags": [{"tagid": 19, "name": "Action"}, {"tagid": 1685, "name": "Co-op"}]}})
        return self.reply(404, {"error": "not_found"})

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        pass


@pytest.fixture
def services():
    Fake.seen = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def run_probe(base, *extra, key=KEY):
    out = io.StringIO()
    code = probe.main(["--ddd-key", key, "--pause", "0", "--ddd-base", base + "/ddd", "--api-base", base, *extra], out)
    return code, out.getvalue()


def test_the_documented_gaps_are_each_asked(services):
    code, text = run_probe(services, "--games", "Portal 2:2011")

    assert code == 0
    for section in ("1. DoesTheDogDie item types", "2. Topics", "3. Finding games", "4. Steam tag names"):
        assert section in text
    assert "name 'Video Game'" in text
    assert "3 topic(s) in total" in text
    assert '"name": "there are spiders"' in text and '"name": "a snake appears"' in text and "a dog dies\"," not in text.split("3. Finding")[0].split("2. Topics")[1].split("]")[1]
    assert "Action" in text and "1685" in text


def test_a_game_is_searched_by_name_and_year_and_by_plain_text(services):
    run_probe(services, "--games", "Portal 2:2011")

    searches = [query for path, query in Fake.seen if path == "/ddd/items"]
    assert {"name": "Portal 2", "releaseYear": "2011"} in [{k: v for k, v in q.items() if k != "_key"} for q in searches]
    assert any(q.get("q") == "Portal 2" for q in searches)  # the app's own second search: the name alone


def test_the_game_is_chosen_over_the_film_and_its_steam_link_field_is_flagged(services):
    _, text = run_probe(services, "--games", "Portal 2:2011")

    assert "chosen for the details: id 2 ('Portal 2', 'Video Game')" in text
    assert "EXTRA FIELDS: steamAppId" in text  # in the hit line
    assert "EXTRA FIELDS (not in the documentation): steamAppId" in text  # in the item
    assert '"topicId": 7' in text and '"yesSum": 4' in text
    assert "a dog dies" not in text.split("the creature ones", 1)[1].split("#####", 1)[0]  # only creature topics are printed from the stats


def test_a_game_with_no_hits_is_reported_and_the_run_goes_on(services):
    _, text = run_probe(services, "--games", "Nothing:2001", "Portal 2:2011")

    assert "no hit to look at in detail" in text
    assert "chosen for the details: id 2" in text


def test_the_probe_says_which_items_the_app_would_take(services):
    _, text = run_probe(services, "--games", "Nothing:2001", "Portal 2:2011")

    assert "THE APP WOULD TAKE: nothing (the game shows as unlisted)" in text
    assert "THE APP WOULD TAKE: 2 ('Portal 2')" in text  # the film of the same name is not taken


def test_the_ready_list_of_confusing_names_is_valid():
    games = [probe.parse_game(text) for text in probe.NAMING_GAMES]

    assert len(games) == 11 and all(year for _, year in games)


def test_a_wrong_key_is_a_result_and_is_never_printed(services):
    code, text = run_probe(services, key="WRONGKEY99887766")

    assert code == 0
    assert "HTTP 401" in text
    assert "WRONGKEY99887766" not in text and KEY not in text
    assert "invalid_api_key" in text and "the key was <key>" in text  # the refusal is shown, and the key a server echoed is hidden


def test_the_key_is_sent_as_a_header_and_not_in_any_address(services):
    run_probe(services, "--games", "Portal 2:2011")

    ddd = [(path, query) for path, query in Fake.seen if path.startswith("/ddd")]
    assert ddd and all(query["_key"] == KEY for _, query in ddd)
    assert all(KEY not in json.dumps({k: v for k, v in query.items() if k != "_key"}) for _, query in ddd)


@pytest.mark.parametrize(("text", "expected"), [("Portal 2:2011", ("Portal 2", 2011)), ("Half-Life: Alyx:2020", ("Half-Life: Alyx", 2020)), ("No Year", ("No Year", None)), ("Odd:abc", ("Odd:abc", None))])
def test_games_are_given_as_name_and_year_and_the_last_colon_splits(text, expected):
    assert probe.parse_game(text) == expected


def test_best_hit_prefers_a_game_of_the_right_year_over_a_film():
    hits = [{"id": 1, "itemTypeName": "Movie", "releaseYear": 2011}, {"id": 3, "itemTypeName": "Video Game", "releaseYear": 2000}, {"id": 2, "itemTypeName": "Video Game", "releaseYear": 2011}]

    assert probe.best_hit(hits, 2011)["id"] == 2
    assert probe.best_hit(hits, None)["id"] == 3
    assert probe.best_hit([hits[0]], 2011)["id"] == 1  # only a film: still shown, the output says its type
    assert probe.best_hit([], 2011) is None


CREATURE_TOPICS = [
    {"id": 165, "name": "there are spiders"},
    {"id": 900, "name": "a dog dies"},
    {"id": 901, "name": "there are rats", "keywords": "rodent"},
    {"id": 902, "name": "there is combat with pirates"},
    {"id": 903, "name": "there are scary animals", "keywords": ["bats", "big cats"]},
]


class CreatureFake(Fake):
    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        query = {key: values[0] for key, values in urllib.parse.parse_qs(url.query).items()}
        Fake.seen.append((url.path, query | {"_key": self.headers.get("X-API-KEY", "")}))
        if url.path == "/ddd/topics":
            return self.reply(200, CREATURE_TOPICS)
        if url.path == "/ddd/items":
            return self.reply(200, [{"id": number, "name": "Grounded", "itemTypeId": 17, "releaseYear": 2022} for number in (5, 6)])
        if url.path in ("/ddd/items/5", "/ddd/items/6"):
            stats = [{"topicId": 165, "yesSum": 3, "noSum": 0}, {"topicId": 901, "yesSum": 2, "noSum": 1}, {"topicId": 902, "yesSum": 50, "noSum": 0}]
            return self.reply(200, {"item": {"topicItemStats": stats}})
        return self.reply(404, {"error": "not_found"})


@pytest.fixture
def creature_services():
    Fake.seen = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), CreatureFake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_creature_words_are_whole_words_and_the_name_wins():
    assert probe.creature_words(CREATURE_TOPICS[3]) == {}  # "combat" is no bat, "pirates" no rats
    assert probe.creature_words(CREATURE_TOPICS[2]) == {"rats / mice": "name"}
    assert probe.creature_words(CREATURE_TOPICS[4]) == {"bats": "keywords", "big cats": "keywords", "cats": "keywords"}


def test_creature_mode_adds_up_duplicate_items_and_lists_candidates_apart(creature_services):
    code, text = run_probe(creature_services, "--creature-topics", "--games", "Grounded:2022")

    assert code == 0 and KEY not in text
    assert "5 topic(s) in total, 4 mention a creature word" in text
    assert "creature topics listed: 2 of 4; the card's ids listed: 165 yes, 214 NO" in text
    main, candidates = text.split("##### CANDIDATES")
    assert "  165 | 6/0 | 1 | there are spiders" in main
    assert "  901 | 4/2 | 1 | there are rats" in main
    assert "  900 | 0/0 | 0 | a dog dies" in main
    assert "there is combat" not in text
    assert "big cats: 1 topic(s)" in candidates and "(word found in 'keywords')" in candidates
    assert "1. DoesTheDogDie item types" not in text  # this mode replaces the usual four parts
    assert not any(path.endswith("/GetTagList/v1/") for path, _ in Fake.seen)


def test_creature_mode_has_its_own_default_games(creature_services):
    run_probe(creature_services, "--creature-topics")

    asked = {query["name"] for path, query in Fake.seen if path == "/ddd/items" and "name" in query}
    assert asked == {probe.parse_game(text)[0] for text in probe.CREATURE_GAMES}