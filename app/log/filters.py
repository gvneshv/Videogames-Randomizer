"""Logging filters that keep secrets out of the logs.

A filter attached to a logger runs before any handler formats the record,
so redacting here protects every destination at once (console, file, a log shipper) instead of having to remember to scrub each one.
"""

import logging


class RedactQueryString(logging.Filter):
    """Replace the query string of one request path with a placeholder in uvicorn's access log.

    Why: Steam redirects the browser back to our login callback with a signed assertion (`openid.sig`, `openid.response_nonce`, ...) in the query string,
    and uvicorn's access log writes the full URL of every request.
    Anyone who can read the logs could replay that URL while it is still accepted (see `app.steam.auth` for the other defences).
    It is only a one-time proof of "this person just logged in", but a proof is exactly what should not sit in log files that get shipped, backed up and shared.

    Only the exact `path` is touched. Other requests keep their query strings, which are useful when debugging.

    uvicorn's access record has `args == (client_addr, method, path_with_query, http_version, status_code)`.
    If that shape ever changes, the filter leaves the record alone rather than guess (and tests/unit/test_log_filters.py fails).
    """

    def __init__(self, path: str) -> None:
        super().__init__()
        self.path = path

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            path, has_query, _query = args[2].partition("?")
            if has_query and path == self.path:
                record.args = (*args[:2], f"{path}?[redacted]", *args[3:])
        return True  # never drop the record, only edit it
    