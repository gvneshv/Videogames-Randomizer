"""Guards the test configuration itself.

Collection of the whole suite once failed on a developer machine because a real DATABASE_URL in the shell beat the test value.
These tests make that class of problem fail loudly and name the cause, instead of 8 modules erroring with an SQLAlchemy message.

The expected values are repeated here on purpose instead of imported from conftest.py:
a guard that reads its expectations from the thing it guards would pass even if someone emptied that block.
"""

import pytest
from pydantic import ValidationError

from app.config import Settings, settings


def test_settings_use_the_forced_test_environment():
    """Every forced value must be what the app actually loaded (nothing from the shell or .env leaked in)."""
    assert settings.steam_api_key == "test-key"
    assert settings.session_secret_key == "test-secret"
    assert settings.user_id_encryption_key == "dGVzdC1rZXktZm9yLXRoZS10ZXN0LXN1aXRlLW9ubHk="
    assert settings.database_url == "sqlite:///:memory:"
    assert settings.app_base_url == "http://localhost:8000"
    assert settings.site_name == "Videogames Randomizer"
    assert settings.contact_email == "privacy@example.test"
    assert settings.release_stage == "Private Beta"
    assert settings.export_dir == "exports-test-unused" and settings.export_retention_days == 7
    assert settings.smtp_host == "" and settings.smtp_security == "starttls" and settings.smtp_from == ""
    assert settings.sync_cooldown_seconds == 600
    assert settings.max_concurrent_syncs == 4
    assert settings.session_max_age_seconds == 30 * 24 * 60 * 60
    assert settings.db_pool_size == 10
    assert settings.db_max_overflow == 10
    assert settings.db_pool_timeout_seconds == 10
    assert settings.log_file == ""
    assert settings.log_level == "INFO"


def test_tests_never_touch_a_real_database():
    """The suite must run on an in-memory SQLite database, never on the developer's gamepicker.db or a Postgres server."""
    assert settings.database_url.startswith("sqlite:///:memory:")


def test_cookie_is_not_secure_over_plain_http():
    """Follows from APP_BASE_URL being http://; a Secure cookie would never be sent back by the TestClient."""
    assert settings.session_https_only is False


def test_a_missing_database_url_fails_instead_of_falling_back_to_sqlite(monkeypatch):
    """Development runs on PostgreSQL, so a forgotten DATABASE_URL must be an error, not a silently created SQLite file."""
    monkeypatch.delenv("DATABASE_URL")
    with pytest.raises(ValidationError, match="database_url"):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_a_missing_encryption_key_fails_at_start_up(monkeypatch):
    """Without the key nobody could ever read the stored account IDs back, so the app must not start without it."""
    monkeypatch.delenv("USER_ID_ENCRYPTION_KEY")
    with pytest.raises(ValidationError, match="user_id_encryption_key"):
        Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.mark.parametrize("bad", ["", "not-a-key", "dGVzdA==", "x" * 44])
def test_a_malformed_encryption_key_fails_at_start_up_with_the_fix_in_the_message(monkeypatch, bad):
    """A typo must be caught when the server starts, not when the first person signs in."""
    monkeypatch.setenv("USER_ID_ENCRYPTION_KEY", bad)
    with pytest.raises(ValidationError, match="Fernet key"):
        Settings(_env_file=None)  # type: ignore[call-arg]
