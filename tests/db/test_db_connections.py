"""A request must never hold a database connection while it waits (app/db/session.py, `run_db`).

The failure these tests guard against was found by a load test, not by a unit test:
50 people opening the page for the first time at once took 16 s and some got 503s, while the same 50 people a minute later took 150 ms.
Each request kept its session (so its PgBouncer server connection) across several worker-thread hops,
and a first visit also commits in the middle (issuing the account ID), which means asking for a second connection while still holding the first.
With more requests than connections, every connection was held by a request that was waiting for a worker thread,
and all worker threads were blocked waiting for a connection: nothing could move until the 10 s pool timeout broke it.
Here the same shape is made small and fast: a pool of 2, 60 simultaneous requests.
"""

import asyncio

import httpx
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import QueuePool

from app.db.models import User
from app.db.session import Base, get_db, run_db
from app.main import app
from app.ratelimit import limiter
from scripts import load_test as lt  # a namespace package: see tests/ops/test_load_test.py

SECRET = "test-secret"  # tests/conftest.py


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def small_pool(tmp_path):
    """A file database behind a pool of ONE connection set: 2 connections, no overflow, a short wait (the shape of PgBouncer's small pool)."""
    engine = create_engine(
        f"sqlite:///{tmp_path / 'pool.db'}",
        connect_args={"check_same_thread": False, "timeout": 30},
        poolclass=QueuePool,
        pool_size=2,
        max_overflow=0,
        pool_timeout=4,
    )
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


# --- run_db itself ----------------------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_run_db_gives_the_connection_back_before_it_returns(small_pool):
    session = sessionmaker(bind=small_pool)()

    await run_db(lambda s: s.execute(text("SELECT 1")), session)

    assert small_pool.pool.checkedout() == 0  # type: ignore[attr-defined]


@pytest.mark.anyio
async def test_run_db_gives_the_connection_back_when_the_call_fails(small_pool):
    session = sessionmaker(bind=small_pool)()

    def fails(s):
        s.execute(text("SELECT 1"))
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        await run_db(fails, session)

    assert small_pool.pool.checkedout() == 0  # type: ignore[attr-defined]


@pytest.mark.anyio
async def test_what_run_db_returns_is_still_readable_afterwards(small_pool):
    """The page is rendered after the session is closed: loaded values must survive (detached objects), not expire and trigger a query."""
    factory = sessionmaker(bind=small_pool)
    with factory() as setup:
        lt.seed(setup, users=1, games=2, pool=5)
    session = factory()

    user = await run_db(lambda s: s.scalars(select(User)).first(), session)

    assert user is not None and user.persona_name == lt.LOADTEST_MARK
    assert small_pool.pool.checkedout() == 0  # type: ignore[attr-defined]


@pytest.mark.anyio
async def test_the_session_can_be_used_again_after_run_db(small_pool):
    session = sessionmaker(bind=small_pool)()

    first = await run_db(lambda s: s.scalar(text("SELECT 1")), session)
    second = await run_db(lambda s: s.scalar(text("SELECT 2")), session)

    assert (first, second) == (1, 2)


# --- The real application under the shape that used to lock it up ------------------------------------------------------------------------


@pytest.mark.anyio
async def test_more_first_visits_than_connections_do_not_lock_the_application_up(small_pool):
    """60 people open the page for the first time at the same moment (each issues an account ID: a write in the middle of the request) on a pool of 2 connections.

    Before `run_db` this ended in 503s after the pool timeout,
    because the 2 connections were held by requests that waited for a worker thread while all 40 worker threads waited for a connection.
    Now every request takes a connection only for the moment it needs one.

    Deliberately no time limit: a stuck request ends as a 503 after the 4 s pool timeout, so the status check is the whole signal,
    and a limit tight enough to mean anything failed on a slow CI runner (3.51 s against 3.5) although every answer was a 200.
    """
    factory = sessionmaker(bind=small_pool)

    def per_request_session():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    with factory() as setup:
        lt.seed(setup, users=60, games=3, pool=9)  # fresh users: no account ID yet
    app.dependency_overrides[get_db] = per_request_session
    limiter.enabled = False
    try:
        transport = httpx.ASGITransport(app=app)

        async def first_visit(index: int) -> int:
            cookie = "session=" + lt.session_cookie(lt.steamid_for(index), SECRET, lt.session_id_for(index))
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver", headers={"Cookie": cookie}, timeout=30) as client:
                return (await client.get("/")).status_code

        statuses = await asyncio.gather(*(first_visit(i) for i in range(60)))
    finally:
        limiter.enabled = True
        app.dependency_overrides.clear()

    assert statuses == [200] * 60, f"{statuses.count(503)} of 60 first visits got a 503"
    assert small_pool.pool.checkedout() == 0  # type: ignore[attr-defined]
