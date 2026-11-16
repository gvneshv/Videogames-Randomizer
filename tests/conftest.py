"""Shared test setup.

`app.config.settings` is a module-level singleton built the moment anything imports `app.*`,
so the test configuration has to be in the process environment before that happens - hence it lives here, at import time of the first conftest, not in a fixture.
"""

import base64
import inspect
import json
import os
import secrets
from typing import Any

import pytest
from itsdangerous import TimestampSigner

# Assigned, never `setdefault`: a developer's real shell variables or `.env`
# (a Postgres DATABASE_URL, a quoted value, an empty one, an https APP_BASE_URL that turns on Secure cookies, a different cooldown)
# must not be able to change what the tests exercise.
# With `setdefault` a stray DATABASE_URL made every test module fail at collection with "Could not parse SQLAlchemy URL".
# Environment variables take precedence over `.env` in pydantic-settings, so forcing them here also shields the tests from that file.
# Anything a test depends on must be listed; tests/ops/test_environment.py fails if this block and the settings drift apart.
TEST_ENVIRONMENT = {
    "STEAM_API_KEY": "test-key",
    "SESSION_SECRET_KEY": "test-secret",
    # A valid Fernet key (32 bytes, URL-safe base64) that protects nothing: it only exists so the tests can encrypt and decrypt account IDs.
    "USER_ID_ENCRYPTION_KEY": "dGVzdC1rZXktZm9yLXRoZS10ZXN0LXN1aXRlLW9ubHk=",
    "DATABASE_URL": "sqlite:///:memory:",
    "APP_BASE_URL": "http://localhost:8000",
    "SITE_NAME": "Videogames Randomizer",
    "CONTACT_EMAIL": "privacy@example.test",
    "RELEASE_STAGE": "Private Beta",
    # Mail must never leave the test run, whatever the developer's .env holds: SMTP_HOST empty means "mail is not set up".
    # The export folder is a name only; tests that write copies point it into tmp_path.
    "EXPORT_DIR": "exports-test-unused",
    "EXPORT_RETENTION_DAYS": "7",
    "SMTP_HOST": "",
    "SMTP_PORT": "587",
    "SMTP_SECURITY": "starttls",
    "SMTP_USERNAME": "",
    "SMTP_PASSWORD": "",
    "SMTP_FROM": "",
    "SYNC_COOLDOWN_SECONDS": "600",
    "MAX_CONCURRENT_SYNCS": "4",
    "SESSION_MAX_AGE_SECONDS": str(30 * 24 * 60 * 60),
    "DB_POOL_SIZE": "10",
    "DB_MAX_OVERFLOW": "10",
    "DB_POOL_TIMEOUT_SECONDS": "10",
    # No log file during tests; tests that need one call configure_logging() with a path in tmp_path.
    "LOG_FILE": "",
    "LOG_LEVEL": "INFO",
    # Read by SlowAPI itself, not by Settings (see app/ratelimit.py).
    # Pinned because it is exactly what a developer sets in the shell for a load test and then forgets, which would turn every rate-limit test into a silent pass.
    "RATELIMIT_ENABLED": "true",
}
os.environ.update(TEST_ENVIRONMENT)


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    """Start every test with empty rate-limit counters.
    They live in process memory and the TestClient always arrives from the same address,
    so without this, tests that press Randomize or Fetch would eat into each other's budget depending on run order."""
    from app.ratelimit import limiter  # imported here: it needs the environment above to be in place first

    limiter.reset()


@pytest.fixture
def accept_terms():
    """Return a function that makes a TestClient do what a browser does when the terms box is ticked and "Sign in through Steam" is pressed: it ends up with the cookie that says so.
    The login callback refuses anyone without it (routers/auth.py), so a test of the callback itself needs this first."""

    def _accept_terms(client) -> None:
        assert client.post("/auth/steam/login", data={"accept": "1"}).status_code == 303  # the real thing, so the cookie is the real one too

    return _accept_terms


@pytest.fixture
def login_as():
    """Return a function that logs a TestClient in as the given SteamID without a live Steam login.

    The app reads the user from a signed session cookie, so this forges that cookie with the test secret, mirroring how Starlette's SessionMiddleware signs it.
    A login is its sign-in row (`user_sessions`), so this writes one into whichever database the test pointed the app at
    (`app.dependency_overrides[get_db]`), if the user exists there; for a user who does not,
    the cookie names a row that is not there, and is refused like a real one would be.
    Returns the sign-in's id (what the cookie's "sid" holds), for tests about the devices list.
    If Starlette changes its cookie format, this is the one place to update.
    """

    def _login_as(client, steamid: str, device: str = "Test browser") -> str:
        from app.db.models import User, UserSession
        from app.db.session import get_db
        from app.main import app

        session_id = "test-" + secrets.token_hex(6)
        override = app.dependency_overrides.get(get_db)
        if override is not None:
            made = override()
            session: Any = next(made) if inspect.isgenerator(made) else made
            try:
                if session.get(User, steamid) is not None:
                    session.add(UserSession(id=session_id, steamid=steamid, device=device))
                    session.commit()
            except Exception:  # a test double that is a broken or dead database on purpose (tests/api/test_error_pages.py): there is nothing to write into, and the test is about that
                pass
            finally:
                if inspect.isgenerator(made):
                    made.close()
        payload = base64.b64encode(json.dumps({"steamid": steamid, "sid": session_id}).encode("utf-8"))
        client.cookies.clear()  # one session cookie only: a jar that already holds one (say, from a sign-in that was started) would send both
        client.cookies.set("session", TimestampSigner("test-secret").sign(payload).decode("utf-8"))
        return session_id

    return _login_as
