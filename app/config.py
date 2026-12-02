"""Application configuration.

All values are sourced from environment variables (or a local .env file during development).
See .env.example for the full list and where to obtain each one.
"""

from pathlib import Path
from typing import Literal

from cryptography.fernet import Fernet
from pydantic import ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    steam_api_key: str
    # Optional key for the DoesTheDogDie.com API (the card's spider and snake warnings, see app/doesthedogdie/).
    # Empty means "feature off": the card hides the section and no request is ever made.
    # Their free tier is for non-commercial use only (docs/ARCHITECTURE.md, section 9).
    doesthedogdie_api_key: str = ""
    app_base_url: str = "http://localhost:8000"
    session_secret_key: str
    # Fernet key that encrypts every user's account ID in the database (see app/account/account_id.py for what that ID is for).
    # Deliberately NOT derived from SESSION_SECRET_KEY: rotating the cookie secret (cheap, just logs everyone out) must not make every stored ID unreadable,
    # and a leak of one key must not hand over the other.
    # There is no default, so a forgotten value fails at start-up; a wrong one would otherwise only show up when the first person signs in.
    # Losing this key makes every stored ID unreadable for good (the IDs could then only be re-issued), so keep a backup of it that is separate from the database backups.
    user_id_encryption_key: str
    # `postgresql+psycopg://user:password@host:port/dbname` (see .env.example for the local docker-compose values).
    # Deliberately has no default: a forgotten value used to mean "quietly create a local SQLite file",
    # and a developer testing on SQLite while production runs PostgreSQL is how bugs like the timestamp shift (docs/ARCHITECTURE.md, section 6) go unnoticed.
    # Now a missing value fails at start-up instead.
    # SQLite (`sqlite:///./gamepicker.db`) still works if you set it yourself; it is the database of the test suite and of throwaway experiments.
    # Always spell the driver out (`+psycopg`): what a bare `postgresql://` selects depends on the SQLAlchemy version (psycopg2, which is not installed, in 2.0).
    database_url: str
    # Optional separate URL for `alembic`, normally the direct PostgreSQL port while `database_url` points at PgBouncer.
    # Schema changes are administration work: they take locks, run long transactions and benefit from a plain session, none of which suits transaction pooling.
    # Unset means "use database_url", which is right for SQLite and for a setup without PgBouncer.
    migration_database_url: str | None = None
    # Connection pool, used for PostgreSQL only (SQLite needs none).
    # These are *per worker process*, so the number of connections arriving at PgBouncer (or PostgreSQL itself) is workers x (db_pool_size + db_max_overflow);
    # keep that below its max_client_conn (or `max_connections`).
    # Each request runs its DB calls on a thread-pool thread (AnyIO's default: 40 per process), so a pool smaller than that makes threads queue for a connection.
    # Behind PgBouncer a client connection is cheap (the real server connections are capped by its pool_size), so 20 is generous without being wasteful;
    # without PgBouncer every one of them is a real PostgreSQL backend, so lower these or raise `max_connections`.
    db_pool_size: int = 10
    db_max_overflow: int = 10
    # How long a request waits for a free connection before failing.
    # SQLAlchemy's default is 30 s, far longer than anyone waits for a page, and a stuck request holding a thread for that long makes the pile-up worse;
    # failing early is kinder.
    db_pool_timeout_seconds: int = 10
    # Shown in the header, page titles and footer.
    # The project is not allowed to use Valve's trademark in its name, so the final name is still open;
    # changing it is a one-line (or one env var) edit, nothing else hard-codes it.
    site_name: str = "Videogames Randomizer"
    # Where people can reach us about their data (deletion, access, questions); shown in the privacy policy and the terms.
    # Optional so the app starts without it, but set it before launch: a privacy policy that says how to reach us has to be right about it.
    # Empty means the two pages point to the author's GitHub profile instead, which is a fallback, not a good contact channel for private requests.
    contact_email: str = ""
    # The release stage shown in the footer; empty hides it. Change it (or clear it) in .env when the beta ends.
    release_stage: str = "Private Beta"
    # Minimum time between two "Fetch my games" calls to Steam for the same user.
    # Re-fetching only matters right after buying something, so 10 minutes costs users nothing but caps what one person (or a script pressing the button) can make us do.
    # One clock for the library and the wishlist: the button fetches both.
    sync_cooldown_seconds: int = 600
    # How many library syncs one worker process runs at the same time; further requests are told to retry shortly instead of queueing.
    # The limit is per process (see docs/ARCHITECTURE.md, "Per-process state").
    max_concurrent_syncs: int = 4
    # Guard against a sync that hides a library by mistake (a half-empty Steam answer, a profile switched to private for a moment).
    # "Fetch my games" hides the games Steam no longer lists, but only when that is a plausible amount:
    # at most this share of the visible library, or `sync_hide_free_allowance` games, whichever is larger (a small library must still be able to lose a refunded game).
    # Above that the sync adds the new games, hides nothing, and says so.
    # An empty answer never hides anything, whatever the sizes.
    sync_hide_max_share: float = 0.5
    sync_hide_free_allowance: int = 10
    # How many games of one person's Steam wishlist are stored (see models.WishlistGame).
    # A cap, not a feature: it bounds the rows one account can add to the shared `games` table and the number of Steam calls one fetch makes.
    # A longer wishlist is cut to the most recently added games and the person is told (`truncated`).
    # Quoted in the privacy policy (a test ties the two).
    max_wishlist_per_user: int = 1000
    # How many folders one person can make (see models.Folder).
    # A cap, not a feature: it keeps one account from growing the table without limit.
    max_folders_per_user: int = 20
    # How long a login lasts without the person visiting.
    # The cookie is re-issued on every response, so this is an inactivity limit (30 days from the last visit), not a fixed lifetime.
    # Shorter means less time for a stolen cookie to be useful; longer means fewer Steam sign-ins.
    # See also the user_sessions rows (app/db/models.py): deleting one signs that device out before the time is up.
    session_max_age_seconds: int = 30 * 24 * 60 * 60
    # Where the application also writes its log (the terminal keeps getting it too); see app/log/setup.py.
    # Relative paths are relative to the working directory, i.e. the project root.
    # `logs/` and `*.log` are in .gitignore. Set it to an empty value to log to the terminal only.
    log_file: str = "logs/app.log"
    # DEBUG, INFO, WARNING or ERROR.
    # INFO records the app's own events (sync outcomes, errors); uvicorn's access log has its own level and is not affected.
    log_level: str = "INFO"
    # Root of the files the app stores for users (today: wallpapers, in `<media_dir>/wallpapers/<steamid>.jpg`; see app/wallpaper/storage.py).
    # Relative paths are relative to the working directory, i.e. the project root; `media/` is in .gitignore.
    # In Docker this is a volume, and the account-deletion command must see the same one as the app.
    media_dir: str = "media"
    # Where `python -m app.account.export` puts the copies of a person's data (one `<steamid>.zip` each; see app/account/data_export.py).
    # Relative paths are relative to the working directory; `exports/` is in .gitignore.
    # The folder is created readable by its owner only.
    # These files hold an account ID and a whole library, so they are short-lived:
    # `python -m app.account.cleanup_exports` deletes the ones older than `export_retention_days`.
    export_dir: str = "exports"
    export_retention_days: int = 7
    # Outgoing mail, used only by `python -m app.account.export --email ...` to send a person their copy.
    # Empty `smtp_host` means "mail is not set up".
    # The site itself never sends mail and stores no addresses (see the privacy policy); the address is typed by the operator, used once and not kept.
    # `smtp_security`: "starttls" (port 587, the usual), "ssl" (port 465) or "none".
    # "none" is accepted for a server on this machine only (a local relay or a test server),
    # because plain SMTP over a network would send the person's data and the password in the clear.
    # `smtp_from` falls back to `contact_email` when empty.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""

    @model_validator(mode="after")
    def _plain_smtp_only_on_this_machine(self) -> "Settings":
        """Refuse unencrypted SMTP to another machine at start-up: the failure would otherwise be a copy of someone's data crossing a network unprotected."""
        if self.smtp_security == "none" and self.smtp_host and self.smtp_host.lower() not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError('SMTP_SECURITY=none is only allowed for SMTP_HOST=localhost (or 127.0.0.1 / ::1); use "starttls" or "ssl" for a remote server')
        return self

    @field_validator("user_id_encryption_key")
    @classmethod
    def _key_must_be_a_fernet_key(cls, value: str) -> str:
        """Refuse a malformed key at start-up (32 random bytes, URL-safe base64), naming the setting and how to make a valid one."""
        try:
            Fernet(value)
        except ValueError:
            raise ValueError(
                "must be a Fernet key (44 characters of URL-safe base64); generate one with: "
                'python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'
            ) from None
        return value

    @property
    def session_https_only(self) -> bool:
        """Whether the session cookie gets the `Secure` flag (browsers then send it only over HTTPS).

        Derived from APP_BASE_URL instead of being a second setting that could disagree with it: a site served at https:// must use Secure cookies,
        and plain-http local development (http://localhost:8000) cannot, or the browser would drop the cookie and login would silently never stick.
        The flag is only an attribute on the Set-Cookie header, so this is correct behind a TLS-terminating proxy too.
        """
        return self.app_base_url.lower().startswith("https://")

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")


def explain_settings_error(error: ValidationError, env_file: Path) -> str:
    """Turn pydantic's wall of text into what a person who just cloned the repository needs to read.

    The usual cause is not a typo but a missing `.env` (a fresh clone, or a command run from the wrong folder), and pydantic's own message,
    a list of "Field required" with internal paths, does not say so.
    Only field NAMES and validator messages are printed, never the values: they are secrets.
    """
    missing = [str(e["loc"][0]).upper() for e in error.errors() if e["type"] == "missing"]
    invalid = [f"  {str(e['loc'][0]).upper()}: {e['msg']}" for e in error.errors() if e["type"] != "missing"]
    lines = ["Configuration is incomplete, so the application cannot start."]
    if missing:
        lines.append("Not set: " + ", ".join(missing))
    lines.extend(invalid)
    if not env_file.is_file():
        lines.append(
            f"There is no {env_file.name} file in {env_file.parent}. Create it from the template and fill it in "
            "(Linux/macOS: cp .env.example .env; Windows PowerShell: Copy-Item .env.example .env), "
            "and run the command from the project folder. README, section Setup, says where each value comes from."
        )
    else:
        lines.append(f"{env_file} exists but does not define the values above (or they are empty). Compare it with .env.example.")
    return "\n".join(lines)


def load_settings() -> Settings:
    """Build the settings, exiting with a readable message instead of a traceback when they are incomplete or invalid."""
    try:
        return Settings()  # type: ignore[call-arg]
    except ValidationError as error:
        raise SystemExit(explain_settings_error(error, Path(".env").resolve())) from None


# Required fields (steam_api_key, session_secret_key, user_id_encryption_key, database_url) are filled from the environment / .env at runtime,
# which static type checkers can't see (hence the ignore inside load_settings).
# Missing values still fail loudly at startup, with a message that says what to do (see explain_settings_error).
settings = load_settings()
