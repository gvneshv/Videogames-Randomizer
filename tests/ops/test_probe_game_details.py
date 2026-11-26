"""The game-card probe (scripts/probe_game_details.py), run against a small local server instead of the real services.

Like the wishlist probe it exists to show the owner what the services REALLY answer, so what matters is that it asks the right questions,
prints the shape of the answers (not the answers), survives a refusal, and never prints a key.
None of these tests claim anything about the real services' answers; the answers here are made up.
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
_spec = importlib.util.spec_from_file_location("probe_game_details", ROOT / "scripts" / "probe_game_details.py")
assert _spec is not None and _spec.loader is not None
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)

DDD_KEY = "DDDKEY0123456789"


class FakeServices(http.server.BaseHTTPRequestHandler):
    """Every service on one port: Steam's GetItems, the store, the Deck report, ProtonDB, the image host and DoesTheDogDie."""

    seen: list[tuple[str, str]] = []

    def _answer(self, method):
        FakeServices.seen.append((method, self.path))
        url = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(url.query)
        if url.path.endswith("/GetItems/v1/"):
            request = json.loads(query["input_json"][0])
            flags = request["data_request"]
            item = {"appid": request["ids"][0]["appid"], "success": 1, "name": "Fake Game"}
            if "include_screenshots" in flags:
                item["screenshots"] = {"all_ages_screenshots": [{"filename": f"s{n}.jpg"} for n in range(1, 6)]}
            if set(flags) == {"include_links"}:  # refused on its own, accepted inside the big request, to see both are reported
                return self.reply(400, "bad flag")
            return self.reply(200, {"response": {"store_items": [item]}})
        if url.path == "/api/appdetails":
            return self.reply(200, {"962130": {"success": True, "data": {"short_description": "Tiny."}}})
        if url.path.endswith("ajaxgetdeckappcompatibilityreport"):
            return self.reply(200, {"success": 1, "results": {"resolved_category": 2}})
        if url.path.startswith("/api/v1/reports/summaries/"):
            return self.reply(200 if "999999999" not in url.path else 404, {"tier": "gold", "total": 41})
        if url.path.startswith("/steam/apps/"):
            return self.reply(200 if url.path.endswith("library_600x900.jpg") else 404, "", "image/jpeg")
        if url.path == "/ddd/items":
            if self.headers.get("X-API-KEY") != DDD_KEY:
                return self.reply(401, "Unauthorized, the key was " + str(self.headers.get("X-API-KEY")), "text/html")  # a server that echoes the key must not leak it through the probe
            return self.reply(200, {"items": [{"id": 77, "name": "Fake Game"}]}, extra={"X-RateLimit-Remaining": "29"})
        if url.path == "/ddd/items/77":
            topics = [{"topic": {"name": "Are there spiders?"}, "yesSum": 12, "noSum": 1}, {"topic": {"name": "Does the dog die?"}, "yesSum": 0, "noSum": 9}]
            return self.reply(200, {"item": {"id": 77, "name": "Fake Game"}, "topicItemStats": topics})
        return self.reply(404, "<html>no</html>", "text/html")

    def do_GET(self):
        self._answer("GET")

    def do_HEAD(self):
        self._answer("HEAD")

    def reply(self, status, body, kind="application/json", extra=None):
        data = (json.dumps(body) if kind == "application/json" else body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def log_message(self, format, *args):
        pass


@pytest.fixture
def services():
    FakeServices.seen = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeServices)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def run_probe(base, *extra):
    out = io.StringIO()
    bases = []
    for name in ("api", "store", "cdn", "protondb"):
        bases += [f"--{name}-base", base]
    code = probe.main(["--appids", "962130", "620", "999999999", "--pause", "0", *bases, "--ddd-base", base + "/ddd", *extra], out)
    return code, out.getvalue()


def test_every_source_is_asked_and_the_shape_of_each_answer_is_printed(services):
    code, text = run_probe(services)

    assert code == 0
    for section in ("1. GetItems", "2. The public store's appdetails", "3. Steam Deck", "4. ProtonDB", "5. Cover files"):
        assert section in text
    assert "'resolved_category': int 2" in text and "'tier': str 'gold'" in text and "'short_description': str 'Tiny.'" in text
    assert "list of 5 item(s), first 3:" in text  # a long list is cut to --items
    assert "'filename': str 's4.jpg'" not in text


def test_each_flag_is_tried_on_its_own_and_a_refused_one_is_a_result(services):
    _, text = run_probe(services)

    for flag in probe.ITEM_FLAGS:
        assert f"{flag}: HTTP" in text
    assert "include_links: HTTP 400" in text and "include_screenshots: HTTP 200; first item keys: appid, name, screenshots, success" in text


def test_the_all_flags_request_is_repeated_for_a_batch_of_every_app_id(services):
    run_probe(services)

    batches = [json.loads(urllib.parse.parse_qs(urllib.parse.urlparse(path).query)["input_json"][0]) for _, path in FakeServices.seen if "GetItems" in path]
    assert [len(batch["ids"]) for batch in batches if len(batch["data_request"]) == len(probe.ITEM_FLAGS)] == [1, 3]
    assert all(batch["context"] == {"language": "english", "country_code": "US"} for batch in batches)
    assert {batch["data_request"].get("include_tag_count") for batch in batches if "include_tag_count" in batch["data_request"]} == {25}  # a number, not true


def test_covers_are_checked_with_head_and_a_missing_one_is_a_404_not_a_crash(services):
    _, text = run_probe(services)

    heads = [path for method, path in FakeServices.seen if method == "HEAD"]
    assert len(heads) == 3 * len(probe.COVER_FILES)
    assert "cover 962130/library_600x900.jpg" in text and "HTTP 404" in text and "HTTP 200" in text
    assert "not JSON" not in text.split("##### 5.", 1)[1]  # a HEAD answer has no body, and that is not reported as a problem


def test_without_a_ddd_key_doesthedogdie_is_skipped_and_never_asked(services):
    _, text = run_probe(services)

    assert "DoesTheDogDie: skipped" in text
    assert not any("/ddd" in path for _, path in FakeServices.seen)


def test_with_a_ddd_key_the_creature_parts_of_the_answer_are_printed_whole_and_the_key_never_is(services):
    _, text = run_probe(services, "--ddd-key", DDD_KEY)

    assert "Are there spiders?" in text and '"yesSum": 12' in text and '"noSum": 1' in text
    assert "Does the dog die?" not in text.split("mentions spider, snake", 1)[1]  # only the parts about the creatures are repeated in full
    assert "x-ratelimit-remaining: 29" in text
    assert DDD_KEY not in text
    ddd_calls = [path for _, path in FakeServices.seen if path.startswith("/ddd")]
    assert ddd_calls == ["/ddd/items?q=Fake%20Game", "/ddd/items/77"]  # about three requests in all, well inside 30 a minute


def test_a_wrong_ddd_key_is_reported_and_not_echoed(services):
    _, text = run_probe(services, "--ddd-key", "WRONGKEY")

    assert "HTTP 401" in text and "no item id found" in text
    assert "the key was <key>" in text and "WRONGKEY" not in text  # the server echoed our key back in its refusal; it is hidden wherever it appears


def test_find_mentions_returns_whole_objects_at_any_depth():
    data = {"a": [{"x": {"title": "Giant SPIDER fight", "yes": 3}}, {"title": "dog"}], "b": "ok"}

    assert probe.find_mentions(data, ("spider", "snake")) == [{"title": "Giant SPIDER fight", "yes": 3}]


def test_find_mentions_returns_the_parent_when_the_votes_sit_next_to_the_name():
    data = {"stats": [{"topic": {"name": "Are there Spiders?"}, "yes": 12, "no": 1}]}

    assert probe.find_mentions(data, ("spider",)) == [{"topic": {"name": "Are there Spiders?"}, "yes": 12, "no": 1}]


def test_a_server_that_is_not_there_is_reported_by_exception_name_only():
    out = io.StringIO()

    probe.main(["--appids", "620", "--pause", "0", "--ddd-key", DDD_KEY, *sum(([f"--{n}-base", "http://127.0.0.1:1"] for n in ("api", "store", "cdn", "protondb")), []), "--ddd-base", "http://127.0.0.1:1"], out)

    text = out.getvalue()
    assert "no answer: ConnectError" in text and DDD_KEY not in text and "Done." in text