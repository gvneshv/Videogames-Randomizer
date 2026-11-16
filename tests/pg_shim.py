"""Opt-in pytest plugin: run the whole suite on a real PostgreSQL server instead of in-memory SQLite.

    $env:PG_TEST_URL = "postgresql+psycopg://gamepicker:gamepicker@127.0.0.1:5432/gamepicker"
    poetry run pytest -p tests.pg_shim

Use the *direct* PostgreSQL port, not PgBouncer's: the plugin creates a database and drops a schema, which is administration work.
The suite is normally SQLite-only (see tests/conftest.py), and SQLite is more forgiving than PostgreSQL about types, timestamps and locking,
so this is how to find the problems that only PostgreSQL reports.
Run it after changing models, migrations or anything in db/crud.py.

Why a plugin instead of a setting: every test module builds its own `create_engine("sqlite:///:memory:", ...)` fixture, and rewriting them all
(or adding a switch to each) would touch a dozen files for something used occasionally.
Here, `sqlalchemy.create_engine` is wrapped instead:
a call that asks for an in-memory SQLite database gets a PostgreSQL engine on a freshly emptied schema; every other call passes through untouched.
The tests themselves, and the SQL they exercise, are unchanged.

Safety: the database named in PG_TEST_URL is never used.
The plugin works in `<name>_test` (created on first use) and wipes that database's `public` schema before every test engine,
so nothing in your development data can be lost.
It refuses to start if PG_TEST_URL is missing.
"""

import os

import pytest
import sqlalchemy
from sqlalchemy.engine import URL, Engine, make_url

_real_create_engine = sqlalchemy.create_engine
_test_url: URL | None = None
_live_engines: list[Engine] = []


def _prepare_test_database(base_url: URL) -> URL:
    """Create `<name>_test` if it does not exist yet and return its URL."""
    name = base_url.database or "postgres"
    test_name = name if name.endswith("_test") else f"{name}_test"
    admin = _real_create_engine(base_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            exists = conn.exec_driver_sql("SELECT 1 FROM pg_database WHERE datname = %s", (test_name,)).scalar()
            if not exists:
                # CREATE DATABASE cannot take a bound parameter, so the identifier is quoted by the dialect instead.
                conn.exec_driver_sql(f"CREATE DATABASE {admin.dialect.identifier_preparer.quote(test_name)}")
    finally:
        admin.dispose()
    return base_url.set(database=test_name)


def _fresh_postgres_engine() -> Engine:
    """Empty the test database, then return an engine on it.
    Engines handed out earlier are disposed so connections do not pile up."""
    assert _test_url is not None
    for old in _live_engines:
        old.dispose()
    _live_engines.clear()
    wiper = _real_create_engine(_test_url, isolation_level="AUTOCOMMIT")
    try:
        with wiper.connect() as conn:
            conn.exec_driver_sql("DROP SCHEMA public CASCADE")
            conn.exec_driver_sql("CREATE SCHEMA public")
    finally:
        wiper.dispose()
    # Same driver argument the app uses behind PgBouncer (see connect_args_for in app/db/session.py, checked by tests/unit/test_db_session.py).
    # Repeated here because this plugin loads before the app's settings exist, so it cannot import the app.
    engine = _real_create_engine(_test_url, connect_args={"prepare_threshold": None})
    _live_engines.append(engine)
    return engine


def _create_engine(url, *args, **kwargs):
    if str(url).startswith("sqlite") and ":memory:" in str(url):
        return _fresh_postgres_engine()
    return _real_create_engine(url, *args, **kwargs)


def pytest_configure(config):
    global _test_url
    raw = os.environ.get("PG_TEST_URL")
    if not raw:
        raise pytest.UsageError("tests.pg_shim needs PG_TEST_URL, e.g. postgresql+psycopg://gamepicker:gamepicker@127.0.0.1:5432/gamepicker")
    base_url = make_url(raw)
    if base_url.get_backend_name() != "postgresql":
        raise pytest.UsageError(f"PG_TEST_URL must be a PostgreSQL URL, got {base_url.get_backend_name()!r}")
    _test_url = _prepare_test_database(base_url)
    sqlalchemy.create_engine = _create_engine


def pytest_report_header(config):
    assert _test_url is not None
    return f"database: PostgreSQL, in-memory SQLite engines redirected to {_test_url.render_as_string(hide_password=True)}"


def pytest_unconfigure(config):
    sqlalchemy.create_engine = _real_create_engine
    for engine in _live_engines:
        engine.dispose()
    _live_engines.clear()