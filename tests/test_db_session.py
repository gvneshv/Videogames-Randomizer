"""Engine configuration: what differs between SQLite and PostgreSQL, checked without connecting to either.

The real behavior (that `prepare_threshold=None` stops psycopg preparing statements, that the pool numbers are accepted)
was checked against a live PostgreSQL server by hand; these tests keep it from drifting: a typo in an option name or a dropped setting would otherwise
only surface in production, because the whole suite runs on SQLite.
"""

from sqlalchemy import create_engine

from app.config import settings
from app.db.session import connect_args_for, pool_options_for

PSYCOPG_URL = "postgresql+psycopg://user:secret@db.example:6432/gamepicker"


def test_sqlite_keeps_the_thread_flag_and_no_pool_tuning():
    """The thread flag is needed because each threadpool call may run on a different thread; SQLite pools reject the PostgreSQL pool options."""
    assert connect_args_for("sqlite:///./gamepicker.db") == {"check_same_thread": False}
    assert pool_options_for("sqlite:///:memory:") == {}


def test_psycopg_turns_off_automatic_prepared_statements():
    """Required behind PgBouncer's transaction pooling, see connect_args_for."""
    assert connect_args_for(PSYCOPG_URL) == {"prepare_threshold": None}


def test_psycopg_pool_uses_the_settings_and_checks_connections():
    assert pool_options_for(PSYCOPG_URL) == {
        "pool_size": settings.db_pool_size,
        "max_overflow": settings.db_max_overflow,
        "pool_timeout": settings.db_pool_timeout_seconds,
        "pool_pre_ping": True,
    }


def test_sqlalchemy_accepts_the_postgresql_options():
    """Building the engine validates every option name and does not open a connection, so no server is needed."""
    engine = create_engine(PSYCOPG_URL, connect_args=connect_args_for(PSYCOPG_URL), **pool_options_for(PSYCOPG_URL))
    assert engine.dialect.driver == "psycopg"
    engine.dispose()