"""SQLAlchemy engine and session factory.

DB calls are synchronous (SQLAlchemy 2.0 sync API) but routes are async,
so callers must run them via `starlette.concurrency.run_in_threadpool` rather than calling session methods directly from an `async def` route -
otherwise a slow query blocks the whole event loop for every user, not just the one making the request.
This matters once there's more than one concurrent user, which is the whole point of sitting behind PgBouncer.

PostgreSQL through psycopg 3 (`postgresql+psycopg://...`) is the database of development and production alike;
SQLite is still supported for the test suite and throwaway experiments.
Everything that differs between them lives in `connect_args_for` and `pool_options_for`, so the rest of the app never asks which one it is talking to.
"""

from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import settings


def connect_args_for(database_url: str) -> dict[str, Any]:
    """Driver-specific connection arguments for `database_url`.
    Shared with alembic/env.py so migrations connect the same way as the app."""
    url = make_url(database_url)
    if url.get_backend_name() == "sqlite":
        # Required for SQLite specifically, since run_in_threadpool executes each call on a different worker thread.
        return {"check_same_thread": False}
    if url.get_backend_name() == "postgresql" and url.get_driver_name() == "psycopg":
        # PgBouncer in transaction-pooling mode hands every transaction to whichever server connection is free,
        # but psycopg's automatic server-side prepared statements (after 5 uses of the same query) live on ONE server connection.
        # The next transaction can land on a different one, and the query then fails ("prepared statement ... does not exist", or "already exists").
        # None turns the automatic preparing off.
        # Cost: a little repeated parsing per query, negligible next to a network round trip.
        # It is set even without PgBouncer, so a deployment that adds it later cannot fail in a way that only shows up under load.
        return {"prepare_threshold": None}
    return {}


def pool_options_for(database_url: str) -> dict[str, Any]:
    """Connection-pool arguments for `database_url`; empty for SQLite.

    SQLite is excluded because its pool classes differ (`:memory:` uses a per-thread pool that rejects `max_overflow`) and a local file needs no tuning.
    For PostgreSQL see the DB_POOL_* settings in app/config.py for how the numbers are meant to be chosen.
    """
    if make_url(database_url).get_backend_name() == "sqlite":
        return {}
    return {
        "pool_size": settings.db_pool_size,
        "max_overflow": settings.db_max_overflow,
        "pool_timeout": settings.db_pool_timeout_seconds,
        # One cheap "is this connection alive?" check per checkout.
        # Without it, the first request after PgBouncer or PostgreSQL restarts (or an idle connection is dropped by a firewall) fails with a broken-connection error.
        "pool_pre_ping": True,
    }


engine = create_engine(
    settings.database_url,
    connect_args=connect_args_for(settings.database_url),
    **pool_options_for(settings.database_url),
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    """FastAPI dependency yielding a request-scoped DB session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()