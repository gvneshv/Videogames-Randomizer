"""The info-section probe (scripts/probe_game_info.py), run against a small local server instead of Steam and PCGamingWiki.

What matters is that it asks the right questions, survives refusals, and keeps two things out of output the owner pastes into a chat:
the API key, and other people's reviews.
The answers here are made up and claim nothing about the real services.
"""

import http.server
import io
import json
import threading
import urllib.parse
from typing import Any

import pytest

from scripts import probe_game_info as probe

KEY = "STEAMKEY0123456789ABCDEF"
REVIEW_TEXT = "my private opinion"
AUTHOR = "76561190000000042"


class FakeServices(http.server.BaseHTTPRequestHandler):
    """Steam's Web API, the store and PCGamingWiki on one port."""

    seen: list[tuple[str, dict]] = []

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        query = {name: values[0] for name, values in urllib.parse.parse_qs(url.query).items()}
        asked: dict[str, Any] = json.loads(query["input_json"]) if "input_json" in query else dict(query)
        FakeServices.seen.append((url.path, {**query, **asked}))
        if url.path.endswith("/GetItems/v1/"):
            country = asked["context"]["country_code"]
            items = [
                {"appid": i["appid"], "success": 1, "type": 0, "name": "Fake™", "game_rating": {"type": "ESRB" if country == "US" else "PEGI", "rating": "x"},
                 "basic_info": {"short_description": "Long text.", "publishers": [{"name": "Pub"}], "franchises": [{"name": "Series"}]}}
                for i in asked["ids"]
            ]
            return self.reply(200, {"response": {"store_items": items}})
        if url.path.endswith("/GetAppReviews/v1/") or url.path.startswith("/appreviews/"):
            if "key" in query and query["key"] != KEY:
                return self.reply(403, "bad key", "text/html")
            if "key" in query:
                return self.reply(429, "slow down, " + query["key"], "text/html")  # a server that echoes the key must not leak it through the probe
            summary = {"review_score_desc": "Very Positive", "total_reviews": 12}
            reviews = [{"review": REVIEW_TEXT, "author": {"steamid": AUTHOR}}]
            body = {"query_summary": summary, "reviews": reviews}
            return self.reply(200, body if url.path.startswith("/appreviews/") else {"response": body})
        if url.path == "/api/appdetails":
            appid = query["appids"]
            if appid == "999":
                return self.reply(200, {appid: {"success": False}})
            data = {"name": "Fake", "metacritic": {"score": 90}, "dlc": list(range(5000, 5012)), "about_the_game": "NOT WANTED"}
            return self.reply(200, {appid: {"success": True, "data": data}})
        if url.path == "/api/appid.php":
            if query["appid"] == "999":
                return self.reply(200, "no such game", "text/html")
            return self.reply(302, "", "text/html", {"Location": "https://wiki.example/Fake_Game"})
        return self.reply(404, "no", "text/html")

    def reply(self, status, body, kind="application/json", extra=None):
        data = (json.dumps(body) if kind == "application/json" else body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        pass


@pytest.fixture
def base():
    FakeServices.seen = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeServices)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def output(base, *extra) -> str:
    out = io.StringIO()
    args = ["--appids", "10", "999", "--countries", "US", "GB", "--pause", "0", "--api-base", base, "--store-base", base, "--wiki-base", base]
    assert probe.main([*args, *extra], out) == 0
    return out.getvalue()


def test_the_key_and_other_peoples_reviews_never_reach_the_output(base):
    text = output(base, "--key", KEY)

    assert KEY not in text and "<key>" in text
    assert REVIEW_TEXT not in text and AUTHOR not in text
    assert "Very Positive" in text and "reviews sent along (not printed): 1" in text


def test_review_totals_are_asked_for_without_any_review_text(base):
    output(base)

    asked = [request for path, request in FakeServices.seen if path.endswith("/GetAppReviews/v1/")]
    assert [(r["appid"], r["purchase_type"], r["num_per_page"], r["languages"], r["review_type"]) for r in asked] == [
        (10, 0, 0, ["all"], 0),
        (999, 0, 0, ["all"], 0),
        (10, 1, 0, ["all"], 0),
    ]
    assert not any("key" in request for _path, request in FakeServices.seen)


def test_it_reports_ratings_by_country_dlc_and_the_wiki_redirect(base):
    text = output(base)

    assert '"ESRB"' in text and '"PEGI"' in text
    assert "dlc count: 12" in text and "5004" in text and "5005" not in text
    assert "NOT WANTED" not in text and "Long text." not in text and '"franchises"' in text
    assert 'no data: {\n "success": false\n}' in text
    assert "Location: https://wiki.example/Fake_Game" in text and "HTTP 200, Location: (none)" in text
    assert text.isascii()
    assert text.rstrip().endswith("Paste everything above this line back into the chat.")


def test_an_unreachable_service_is_a_line_in_the_report_not_a_crash():
    text = output("http://127.0.0.1:9")

    assert text.count("-> no answer: ConnectError") >= 8
    assert "Done." in text