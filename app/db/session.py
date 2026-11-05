"""SQLAlchemy engine and session factory.

DB calls are synchronous (SQLAlchemy 2.0 sync API) but routes are async,
so callers must run them via `starlette.concurrency.run_in_threadpool` rather than calling session methods directly from an `async def` route -
otherwise a slow query blocks the whole event loop for every user, not just the one making the request.
This matters once there's more than one concurrent user, which is the whole point of sitting behind PgBouncer.

Use `run_db` for that, not a bare `run_in_threadpool`: it also gives the connection back before the call returns to the event loop.
Why that matters (found under load, see docs/ARCHITECTURE.md, "Database sessions and connections"): a session keeps its connection from the first query until it is closed,
and behind PgBouncer's transaction pooling that connection is one of only `default_pool_size` real PostgreSQL connections.
A request that holds one while it waits for a worker thread, and then needs a second one (any `commit()` followed by another query),
can wait for a connection that is held by a request waiting for a thread that this request occupies.
Enough such requests at once and every worker thread is blocked, no holder can continue, and only the pool timeouts (10 s) break the knot.

PostgreSQL through psycopg 3 (`postgresql+psycopg://...`) is the database of development and production alike;
SQLite is still supported for the test suite and throwaway experiments.
Everything that differs between them lives in `connect_args_for` and `pool_options_for`, so the rest of the app never asks which one it is talking to.
"""

from collections.abc import Callable
from typing import Any, TypeVar

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from starlette.concurrency import run_in_threadpool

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


T = TypeVar("T")


async def run_db(fn: Callable[..., T], db: Session, *args: Any, **kwargs: Any) -> T:
    """Run `fn(db, *args, **kwargs)` in a worker thread and release the session's connection before returning to the event loop.

    The one way request code talks to the database.
    The rule it enforces: **a request never holds a database connection while it waits** (for a thread, for the event loop, for Steam, for the rendering of a page).
    Each call takes a connection, does its work and gives it back, even when `fn` raises.

    Closing is safe because every function in `app.db.crud` that writes commits for itself (a test pins that), so nothing uncommitted can be thrown away,
    and because objects it returned stay readable:
    `close()` detaches them with their loaded values (unlike commit or rollback, which would expire them and make the template touch the database while rendering).
    Do not rely on lazy-loaded relationships of a returned object; load what the caller needs inside `fn`.
    The session object itself stays usable: the next call simply takes a new connection.
    """

    def call() -> T:
        try:
            return fn(db, *args, **kwargs)
        finally:
            db.close()

    return await run_in_threadpool(call)