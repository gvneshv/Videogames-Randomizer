"""The wishlist probe (scripts/probe_wishlist.py), run against a small local server instead of Steam.

The probe exists to show the owner what Steam REALLY answers, so what matters is that it asks the right questions in the right order,
prints the shape of the answers and, above all, never prints the API key.
Steam itself is not reachable from the test suite, and these tests do not claim anything about its real answers; they use made-up ones.
"""

import http.server
import importlib.util
import io
import json
import pathlib
import threading
import urllib.parse

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "probe_wishlist.py"
_spec = importlib.util.spec_from_file_location("probe_wishlist", SCRIPT)
assert _spec is not None and _spec.loader is not None
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)

KEY = "ABCDEF0123456789ABCDEF0123456789"
STEAMID = "76561198000000001"


class FakeSteam(http.server.BaseHTTPRequestHandler):
    """Answers like a plausible Steam: the wishlist needs only a SteamID, game data refuses a request without a key, the store sends HTML."""

    seen: list[str] = []

    def do_GET(self):
        FakeSteam.seen.append(self.path)
        url = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(url.query)
        if url.path.endswith("/GetWishlist/v1/"):
            body = {"response": {"items": [{"appid": n, "priority": n, "date_added": 1700000000 + n} for n in range(1, 8)]}}
            return self.reply(200, body)
        if url.path.endswith("/GetWishlistItemCount/v1/"):
            return self.reply(200, {"response": {"count": 7}})
        if url.path.endswith("/GetItems/v1/"):
            if "key" not in query:
                return self.reply(403, "Forbidden: the key is " + KEY, "text/html")  # a server that echoes the key must not leak it through the probe
            return self.reply(200, {"response": {"store_items": []}})
        return self.reply(200, "<html>no</html>", "text/html")

    def reply(self, status, body, kind="application/json"):
        data = (json.dumps(body) if kind == "application/json" else body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):  # keep the test output quiet
        pass


@pytest.fixture
def steam():
    FakeSteam.seen = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeSteam)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def run_probe(base, *extra):
    out = io.StringIO()
    code = probe.main(["--steamid", STEAMID, "--api-base", base, "--store-base", base, *extra], out)
    return code, out.getvalue()


def test_the_shape_of_a_wishlist_answer_is_printed_but_only_the_first_items(steam):
    code, text = run_probe(steam)

    assert code == 0
    assert "'appid': int 1" in text and "'priority': int 1" in text and "'date_added': int 1700000001" in text
    assert "list of 7 item(s), first 3:" in text
    assert "'appid': int 4" not in text  # the fourth item is not shown
    assert "'count': int 7" in text


def test_items_sets_how_many_list_entries_are_shown(steam):
    _, text = run_probe(steam, "--items", "5")

    assert "first 5:" in text and "'appid': int 5" in text and "'appid': int 6" not in text


def test_without_a_key_only_keyless_requests_are_made(steam):
    run_probe(steam)

    assert FakeSteam.seen and not any("key=" in path for path in FakeSteam.seen)
    assert len(FakeSteam.seen) == 4  # GetWishlist, GetWishlistItemCount, GetItems, appdetails


def test_with_a_key_every_keyable_request_is_made_both_ways_and_the_key_is_never_printed(steam):
    _, text = run_probe(steam, "--key", KEY)

    with_key = [path for path in FakeSteam.seen if f"key={KEY}" in path]
    assert len(FakeSteam.seen) == 7 and len(with_key) == 3  # three endpoints twice, plus appdetails once
    assert KEY not in text  # neither in a printed address nor in a body that echoed it back
    assert "key=<key>" in text


def test_a_refusal_is_a_result_not_a_crash(steam):
    _, text = run_probe(steam)

    assert "GetItems (store item data), no key" in text
    assert "HTTP 403" in text and "not JSON" in text


def test_a_server_that_is_not_there_is_reported_by_exception_name_only():
    out = io.StringIO()

    probe.main(["--steamid", STEAMID, "--key", KEY, "--api-base", "http://127.0.0.1:1", "--store-base", "http://127.0.0.1:1"], out)

    assert "no answer: ConnectError" in out.getvalue()
    assert KEY not in out.getvalue()


def test_a_steamid_that_is_not_a_number_is_refused():
    with pytest.raises(SystemExit):
        probe.main(["--steamid", "gaben"], io.StringIO())


@pytest.mark.parametrize(
    "value, expected",
    [({}, "empty object"), ([], "empty list"), (True, "bool True"), (None, "null None"), ("x" * 200, "...")],
)
def test_describe_handles_empty_and_scalar_values(value, expected):
    assert expected in probe.describe(value, 3)