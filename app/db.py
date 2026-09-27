"""SQLAlchemy engine and session factory.

DB calls are synchronous (SQLAlchemy 2.0 sync API) but routes are async,
so callers must run them via `starlette.concurrency.run_in_threadpool` rather than calling session methods directly from an `async def` route -
otherwise a slow query blocks the whole event loop for every user, not just the one making the request.
This matters once there's more than one concurrent user, which is the whole point of eventually sitting behind PgBouncer.
"""

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import settings

# check_same_thread=False is required for SQLite specifically, since run_in_threadpool executes each call on a different worker thread.
connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, connect_args=connect_args)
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
