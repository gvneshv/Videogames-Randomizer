"""`users.last_seen`: written at most once a day, only for a signed-in user, and filled in for everyone by the migration that adds it."""

import datetime
import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import crud
from app.db.models import User, UserSession
from app.db.session import Base, get_db
from app.main import app

STEAMID = "76561198000000001"
DAY = datetime.timedelta(days=1)


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def db_client(db):
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.clear()


def _seen(db, steamid=STEAMID):
    db.expire_all()
    return db.get(User, steamid).last_seen


def _set_seen(db, value, steamid=STEAMID):
    db.execute(sa.update(User).where(User.steamid == steamid).values(last_seen=value))
    db.commit()


# --- crud ------------------------------------------------------------------------------------------------------------------------------


def test_a_new_account_starts_with_its_creation_time(db):
    before = crud.utcnow()
    crud.get_or_create_user(db, STEAMID)
    assert before <= _seen(db) <= crud.utcnow()


def test_touch_writes_when_there_is_no_date_yet(db):
    crud.get_or_create_user(db, STEAMID)
    _set_seen(db, None)
    now = crud.utcnow()

    assert crud.touch_last_seen(db, STEAMID, now) is True
    assert _seen(db) == now


def test_touch_does_not_write_twice_within_a_day(db):
    crud.get_or_create_user(db, STEAMID)
    start = crud.utcnow()
    _set_seen(db, start)

    assert crud.touch_last_seen(db, STEAMID, start + DAY - datetime.timedelta(seconds=1)) is False
    assert _seen(db) == start


def test_touch_writes_again_after_a_day(db):
    """Exactly a day old counts as old: the boundary is `<=`, so a daily visitor is recorded every day and never every other day."""
    crud.get_or_create_user(db, STEAMID)
    start = crud.utcnow()
    _set_seen(db, start)

    assert crud.touch_last_seen(db, STEAMID, start + DAY) is True
    assert _seen(db) == start + DAY


def test_touch_never_creates_a_user(db):
    assert crud.touch_last_seen(db, "nobody") is False
    assert db.get(User, "nobody") is None


def test_the_session_state_is_the_date_and_the_sign_in_in_one_read(db):
    crud.get_or_create_user(db, STEAMID)
    moment = crud.utcnow()
    _set_seen(db, moment)
    sid = crud.create_session(db, STEAMID, "Firefox on Linux", datetime.timedelta(days=30), now=moment)

    assert crud.get_session_state(db, STEAMID) == (moment, None, False)  # no sign-in row asked for: nothing found
    assert crud.get_session_state(db, STEAMID, sid) == (moment, moment, False)
    assert crud.get_session_state(db, STEAMID, "someone-elses") == (moment, None, False)
    assert crud.get_session_state(db, "nobody") is None


# --- the request path ------------------------------------------------------------------------------------------------------------------


def test_a_signed_in_request_after_a_day_records_the_visit(db, db_client, login_as):
    crud.get_or_create_user(db, STEAMID)
    old = crud.utcnow() - 3 * DAY
    _set_seen(db, old)
    login_as(db_client, STEAMID)

    db_client.get("/")

    assert _seen(db) > old + 2 * DAY


def test_a_signed_in_request_after_a_day_also_refreshes_the_devices_last_use(db, db_client, login_as):
    crud.get_or_create_user(db, STEAMID)
    sid = login_as(db_client, STEAMID)
    old = crud.utcnow() - 3 * DAY
    db.execute(sa.update(UserSession).where(UserSession.id == sid).values(last_used=old))
    db.commit()

    db_client.get("/")

    db.expire_all()
    assert db.get(UserSession, sid).last_used > old + 2 * DAY  # type: ignore[union-attr]


def test_a_request_within_a_day_does_not_touch_the_device_row_either(db, db_client, login_as, monkeypatch):
    crud.get_or_create_user(db, STEAMID)
    login_as(db_client, STEAMID)
    attempts = []
    real = crud.touch_session
    monkeypatch.setattr(crud, "touch_session", lambda *args, **kwargs: attempts.append(args) or real(*args, **kwargs))

    db_client.get("/")

    assert attempts == []


def test_another_devices_refresh_does_not_touch_this_ones_row(db, db_client, login_as):
    crud.get_or_create_user(db, STEAMID)
    mine = login_as(db_client, STEAMID)
    theirs = crud.create_session(db, STEAMID, "Other", datetime.timedelta(days=30))
    old = crud.utcnow() - 3 * DAY
    db.execute(sa.update(UserSession).values(last_used=old))
    db.commit()

    db_client.get("/")

    db.expire_all()
    assert db.get(UserSession, mine).last_used > old  # type: ignore[union-attr]
    assert db.get(UserSession, theirs).last_used == old  # type: ignore[union-attr]


def test_a_request_within_a_day_changes_nothing_and_does_not_even_try(db, db_client, login_as, monkeypatch):
    """Most requests must cost no write at all: not an UPDATE that matches no row, but no statement."""
    crud.get_or_create_user(db, STEAMID)
    recent = crud.utcnow() - datetime.timedelta(hours=1)
    _set_seen(db, recent)
    login_as(db_client, STEAMID)
    attempts = []
    real = crud.touch_last_seen
    monkeypatch.setattr(crud, "touch_last_seen", lambda *args, **kwargs: attempts.append(args) or real(*args, **kwargs))

    db_client.get("/")

    assert _seen(db) == recent
    assert attempts == []


def test_a_rejected_cookie_is_not_a_visit(db, db_client, login_as):
    """A cookie from before "log out on all devices" must not keep an abandoned account alive."""
    crud.get_or_create_user(db, STEAMID)
    old = crud.utcnow() - 3 * DAY
    _set_seen(db, old)
    login_as(db_client, STEAMID)
    crud.revoke_all_sessions(db, STEAMID)  # the cookie's sign-in is gone

    db_client.get("/")

    assert _seen(db) == old


def test_a_visitor_who_is_not_signed_in_is_not_recorded(db, client):
    crud.get_or_create_user(db, STEAMID)
    old = crud.utcnow() - 3 * DAY
    _set_seen(db, old)

    client.get("/")

    assert _seen(db) == old


# --- the migration ---------------------------------------------------------------------------------------------------------------------


def _migration():
    path = next((Path(__file__).resolve().parent.parent / "alembic" / "versions").glob("*_add_last_seen_to_users.py"))
    spec = importlib.util.spec_from_file_location("add_last_seen", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_migration_gives_every_existing_account_the_day_of_the_migration(tmp_path):
    """Existing accounts must not read as inactive since the beginning of time: the purge measures from this value.

    A SQLite FILE on purpose (not the shared test database): this test builds the old `users` table itself.
    On PostgreSQL the migration is exercised for real by `alembic upgrade head` + `alembic check` in scripts/check.sh and CI.
    """
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE users (steamid VARCHAR PRIMARY KEY, created_at DATETIME)"))
        connection.execute(sa.text("INSERT INTO users VALUES ('1', '2020-01-01 00:00:00'), ('2', '2021-06-01 00:00:00')"))
        before = crud.utcnow()
        with Operations.context(MigrationContext.configure(connection)):
            _migration().upgrade()
        after = crud.utcnow()
        values = [row[0] for row in connection.execute(sa.text("SELECT last_seen FROM users ORDER BY steamid"))]

    assert len(values) == 2
    for value in values:
        moment = datetime.datetime.fromisoformat(value) if isinstance(value, str) else value
        assert before - DAY < moment < after + DAY and moment.year >= 2026  # the migration's day, not created_at


def test_the_migration_chain_has_one_head_and_this_one_is_in_it():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parent.parent / "alembic"))
    heads = ScriptDirectory.from_config(config).get_heads()
    assert len(heads) == 1
    assert "b6e3a9d14c58" in [revision.revision for revision in ScriptDirectory.from_config(config).walk_revisions()]


def test_the_model_column_is_nullable_and_dated_like_the_others():
    column = User.__table__.columns["last_seen"]
    assert column.nullable is True and isinstance(column.type, sa.DateTime) and column.type.timezone is False
