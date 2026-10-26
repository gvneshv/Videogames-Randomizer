"""Application configuration.

All values are sourced from environment variables (or a local .env file during development).
See .env.example for the full list and where to obtain each one.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    steam_api_key: str
    app_base_url: str = "http://localhost:8000"
    session_secret_key: str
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
    # Minimum time between two "Fetch my games" calls to Steam for the same user.
    # Re-fetching only matters right after buying something, so 10 minutes costs users nothing but caps what one person (or a script pressing the button) can make us do.
    sync_cooldown_seconds: int = 600
    # How many library syncs one worker process runs at the same time; further requests are told to retry shortly instead of queueing.
    # The limit is per process (see docs/ARCHITECTURE.md, "Per-process state").
    max_concurrent_syncs: int = 4
    # How long a login lasts without the person visiting.
    # The cookie is re-issued on every response, so this is an inactivity limit (30 days from the last visit), not a fixed lifetime.
    # Shorter means less time for a stolen cookie to be useful; longer means fewer Steam sign-ins.
    # See also users.session_version for revoking sessions before they expire.
    session_max_age_seconds: int = 30 * 24 * 60 * 60
    # Where the application also writes its log (the terminal keeps getting it too); see app/logging_setup.py.
    # Relative paths are relative to the working directory, i.e. the project root.
    # `logs/` and `*.log` are in .gitignore. Set it to an empty value to log to the terminal only.
    log_file: str = "logs/app.log"
    # DEBUG, INFO, WARNING or ERROR.
    # INFO records the app's own events (sync outcomes, errors); uvicorn's access log has its own level and is not affected.
    log_level: str = "INFO"

    @property
    def session_https_only(self) -> bool:
        """Whether the session cookie gets the `Secure` flag (browsers then send it only over HTTPS).

        Derived from APP_BASE_URL instead of being a second setting that could disagree with it: a site served at https:// must use Secure cookies,
        and plain-http local development (http://localhost:8000) cannot, or the browser would drop the cookie and login would silently never stick.
        The flag is only an attribute on the Set-Cookie header, so this is correct behind a TLS-terminating proxy too.
        """
        return self.app_base_url.lower().startswith("https://")

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")


# Required fields (steam_api_key, session_secret_key, database_url) are filled from the environment / .env at runtime,
# which static type checkers can't see - hence the ignore.
# Missing values still fail loudly at startup.
settings = Settings()  # type: ignore[call-arg]