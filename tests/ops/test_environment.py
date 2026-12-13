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
    assert settings.doesthedogdie_api_key == ""
    assert settings.user_id_encryption_key == "dGVzdC1rZXktZm9yLXRoZS10ZXN0LXN1aXRlLW9ubHk="
    assert settings.database_url == "sqlite:///:memory:"
    assert settings.app_base_url == "http://localhost:8000"
    assert settings.site_name == "Videogames Randomizer"
    assert settings.contact_email == "privacy@example.test"
    assert settings.release_stage == "Beta"
    assert settings.export_dir == "exports-test-unused" and settings.export_retention_days == 7
    assert settings.smtp_host == "" and settings.smtp_security == "starttls" and settings.smtp_from == ""
    assert settings.sync_cooldown_seconds == 600
    assert settings.max_concurrent_syncs == 4
    assert settings.max_wishlist_per_user == 1000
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


# --- start-up error when the configuration is incomplete -------------------------------------------------------------------------------


def test_incomplete_settings_exit_with_a_readable_message(tmp_path, monkeypatch, capsys):
    """A fresh clone has no .env: the message must name what is missing and what to do, and must not be a traceback."""
    from app.config import load_settings

    for name in ("STEAM_API_KEY", "SESSION_SECRET_KEY", "USER_ID_ENCRYPTION_KEY", "DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit) as raised:
        load_settings()

    message = str(raised.value)
    assert "STEAM_API_KEY" in message and "DATABASE_URL" in message
    assert "no .env file" in message and "cp .env.example .env" in message and "Copy-Item .env.example .env" in message
    assert "Traceback" not in message


def test_an_existing_env_file_is_not_called_missing(tmp_path, monkeypatch):
    from app.config import load_settings

    for name in ("STEAM_API_KEY", "SESSION_SECRET_KEY", "USER_ID_ENCRYPTION_KEY", "DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / ".env").write_text("STEAM_API_KEY=\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit) as raised:
        load_settings()

    assert "no .env file" not in str(raised.value)
    assert "exists but does not define" in str(raised.value)


def test_the_message_never_contains_a_secret_value(tmp_path, monkeypatch):
    """An invalid value (a bad encryption key) is reported by field and reason only: the value itself is a secret."""
    from app.config import load_settings

    secret = "super-secret-value-do-not-print"
    monkeypatch.setenv("USER_ID_ENCRYPTION_KEY", secret)
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit) as raised:
        load_settings()

    assert secret not in str(raised.value)
    assert "USER_ID_ENCRYPTION_KEY" in str(raised.value)


def test_the_stage_label_is_plain_beta_by_default():
    """The suite pins RELEASE_STAGE (conftest.py), so the default a real server gets is checked on the class itself."""
    assert type(settings).model_fields["release_stage"].default == "Beta"