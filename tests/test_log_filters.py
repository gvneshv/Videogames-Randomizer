"""The access-log filter that keeps Steam's signed login assertion out of the logs."""

import logging

import pytest

from app.log.filters import RedactQueryString
from app.routers.auth import CALLBACK_PATH

SECRET = "SECRET-SIGNATURE-VALUE"


def access_record(path_with_query: str) -> logging.LogRecord:
    """A record shaped exactly like uvicorn's access log: (client_addr, method, path_with_query, http_version, status_code)."""
    return logging.LogRecord(
        "uvicorn.access", logging.INFO, __file__, 0, '%s - "%s %s HTTP/%s" %d', ("127.0.0.1:50000", "GET", path_with_query, "1.1", 303), None
    )


def rendered(path_with_query: str) -> str:
    record = access_record(path_with_query)
    assert RedactQueryString(CALLBACK_PATH).filter(record) is True  # never drops the record
    return record.getMessage()


def test_the_callback_query_string_is_replaced_in_the_formatted_line():
    line = rendered(f"{CALLBACK_PATH}?openid.mode=id_res&openid.sig={SECRET}&openid.response_nonce=2026-10-09T06%3A30%3A49Zx")

    assert SECRET not in line and "openid" not in line
    assert f'"GET {CALLBACK_PATH}?[redacted] HTTP/1.1" 303' in line  # the rest of the line is untouched
    assert line.startswith("127.0.0.1:50000 - ")


@pytest.mark.parametrize(
    "path",
    ["/", "/?notice=login_failed", "/games/refresh", f"{CALLBACK_PATH}-lookalike?x=1", f"/other{CALLBACK_PATH}?x=1", "/static/css/app.css?v=3"],
)
def test_other_requests_keep_their_query_strings(path):
    assert rendered(path) == f'127.0.0.1:50000 - "GET {path} HTTP/1.1" 303'


def test_the_callback_without_a_query_string_is_unchanged():
    assert rendered(CALLBACK_PATH) == f'127.0.0.1:50000 - "GET {CALLBACK_PATH} HTTP/1.1" 303'


def test_a_record_of_an_unexpected_shape_is_left_alone():
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 0, "plain message", None, None)

    assert RedactQueryString(CALLBACK_PATH).filter(record) is True
    assert record.getMessage() == "plain message"


def test_the_app_installs_the_filter_on_uvicorns_access_logger():
    import app.main  # noqa: F401  (importing the app is what installs it)

    installed = [f for f in logging.getLogger("uvicorn.access").filters if isinstance(f, RedactQueryString)]
    assert installed and installed[0].path == CALLBACK_PATH
