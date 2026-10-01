"""Ensures app.config.Settings() can be instantiated during test collection without requiring a real .env file -
Settings is a module-level singleton built at import time, so these must be set before anything imports app.*.
"""

import base64
import json
import os

import pytest
from itsdangerous import TimestampSigner

os.environ.setdefault("STEAM_API_KEY", "test-key")
os.environ.setdefault("SESSION_SECRET_KEY", "test-secret")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")


@pytest.fixture
def login_as():
    """Return a function that logs a TestClient in as the given SteamID without a live Steam login.

    The app reads the user from a signed session cookie, so this forges that cookie with the test secret, mirroring how Starlette's SessionMiddleware signs it.
    If Starlette changes its cookie format, this is the one place to update.
    """

    def _login_as(client, steamid: str) -> None:
        payload = base64.b64encode(json.dumps({"steamid": steamid}).encode("utf-8"))
        client.cookies.set("session", TimestampSigner("test-secret").sign(payload).decode("utf-8"))

    return _login_as