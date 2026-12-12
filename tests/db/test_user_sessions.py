"""The `user_sessions` table: creating, refreshing, listing and deleting sign-ins (app/db/crud.py), and its migration."""

import datetime
import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, func, select, update
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import crud
from app.db.models import User, UserSession
from app.db.session import Base

ME, OTHER = "76561198000000001", "76561198000000002"
DAY = datetime.timedelta(days=1)
MONTH = datetime.timedelta(days=30)
NOW = datetime.datetime(2026, 11, 10, 12, 0, 0)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    crud.get_or_create_user(session, ME)
    crud.get_or_create_user(session, OTHER)
    try:
        yield session
    finally:
        session.close()


def sign_in(db, steamid=ME, device="Firefox on Linux", when=NOW):
    sid = crud.create_session(db, steamid, device, MONTH, now=when)
    assert sid is not None
    return sid


def count(db, steamid=None) -> int:
    stmt = select(func.count()).select_from(UserSession)
    if steamid:
        stmt = stmt.where(UserSession.steamid == steamid)
    return db.scalar(stmt) or 0


# ---- creating --------------------------------------------------------------------------------------------------------------------------


def test_a_new_sign_in_is_stored_with_its_device_and_times(db):
    sid = sign_in(db, device="Chrome on Android")

    row = db.get(UserSession, sid)
    assert row is not None
    assert (row.steamid, row.device, row.created_at, row.last_used) == (ME, "Chrome on Android", NOW, NOW)


def test_ids_are_unique_and_unguessable_looking(db):
    ids = {sign_in(db) for _ in range(30)}

    assert len(ids) == 30  # every call returned a different token (the cap of 20 rows is tested below)
    assert all(len(sid) >= 30 for sid in ids)


def test_an_unknown_user_gets_no_sign_in_and_is_not_created(db):
    assert crud.create_session(db, "nobody", "Firefox", MONTH) is None
    assert count(db) == 0
    assert db.get(crud.User, "nobody") is None


def test_signing_in_drops_this_users_expired_sign_ins_only(db):
    old = sign_in(db, when=NOW - MONTH - DAY)
    recent = sign_in(db, when=NOW - DAY)
    others_old = sign_in(db, OTHER, when=NOW - MONTH - DAY)

    new = crud.create_session(db, ME, "Edge on Windows", MONTH, now=NOW)

    kept = {s.id for s in crud.list_sessions(db, ME)}
    assert kept == {recent, new} and old not in kept
    assert db.get(UserSession, others_old) is not None  # someone else's housekeeping happens at their own sign-in


def test_a_sign_in_exactly_at_the_limit_is_still_alive(db):
    edge = sign_in(db, when=NOW - MONTH)  # last used exactly `expire_after` ago: not "longer than"

    crud.create_session(db, ME, "x", MONTH, now=NOW)

    assert db.get(UserSession, edge) is not None


def test_more_than_the_maximum_drops_the_least_recently_used(db):
    first = sign_in(db, when=NOW - 40 * datetime.timedelta(hours=1))
    for hours in range(39, 39 - (crud.MAX_SESSIONS_PER_USER - 1), -1):
        sign_in(db, when=NOW - hours * datetime.timedelta(hours=1))
    assert count(db, ME) == crud.MAX_SESSIONS_PER_USER

    newest = sign_in(db, when=NOW)

    assert count(db, ME) == crud.MAX_SESSIONS_PER_USER
    assert db.get(UserSession, first) is None and db.get(UserSession, newest) is not None


def test_the_maximum_is_per_user(db):
    for _ in range(crud.MAX_SESSIONS_PER_USER):
        sign_in(db, OTHER)

    sign_in(db, ME)

    assert count(db, OTHER) == crud.MAX_SESSIONS_PER_USER and count(db, ME) == 1


def test_it_commits_for_itself(db):
    sid = sign_in(db)
    db.rollback()

    assert db.get(UserSession, sid) is not None


# ---- refreshing and listing ------------------------------------------------------------------------------------------------------------


def test_last_used_is_refreshed_once_it_is_a_day_old_and_not_before(db):
    sid = sign_in(db, when=NOW)

    assert crud.touch_session(db, sid, now=NOW + DAY - datetime.timedelta(seconds=1)) is False
    assert db.get(UserSession, sid).last_used == NOW  # type: ignore[union-attr]
    assert crud.touch_session(db, sid, now=NOW + DAY) is True
    db.expire_all()
    assert db.get(UserSession, sid).last_used == NOW + DAY  # type: ignore[union-attr]


def test_touching_an_unknown_sign_in_does_nothing(db):
    assert crud.touch_session(db, "nope", now=NOW) is False
    assert count(db) == 0


def test_the_list_is_this_users_most_recently_used_first(db):
    a = sign_in(db, device="A", when=NOW - 3 * DAY)
    b = sign_in(db, device="B", when=NOW - DAY)
    c = sign_in(db, device="C", when=NOW - 2 * DAY)
    sign_in(db, OTHER, device="not mine")

    assert [s.id for s in crud.list_sessions(db, ME)] == [b, c, a]


# ---- deleting --------------------------------------------------------------------------------------------------------------------------


def test_deleting_one_sign_in_leaves_the_others(db):
    keep, drop = sign_in(db), sign_in(db)

    assert crud.delete_session(db, ME, drop) is True

    assert [s.id for s in crud.list_sessions(db, ME)] == [keep]


def test_nobody_can_delete_someone_elses_sign_in(db):
    theirs = sign_in(db, OTHER)

    assert crud.delete_session(db, ME, theirs) is False

    assert db.get(UserSession, theirs) is not None


def test_deleting_one_that_is_already_gone_is_harmless(db):
    assert crud.delete_session(db, ME, "gone") is False


def test_revoking_all_deletes_every_row_of_that_user_only(db):
    sign_in(db)
    sign_in(db)
    theirs = sign_in(db, OTHER)

    crud.revoke_all_sessions(db, ME)

    assert count(db, ME) == 0 and db.get(UserSession, theirs) is not None


def test_revoking_all_for_an_unknown_user_changes_nothing(db):
    mine = sign_in(db)

    crud.revoke_all_sessions(db, "nobody")

    assert db.get(UserSession, mine) is not None
    assert db.get(User, "nobody") is None


def test_two_devices_used_on_the_same_day_are_listed_newest_sign_in_first(db):
    """`last_used` only moves once a day, so the sign-in time breaks the tie."""
    day = crud.utcnow().replace(hour=12, minute=0, second=0, microsecond=0)
    older = crud.create_session(db, ME, "Firefox on Linux", datetime.timedelta(days=30), now=day)
    newer = crud.create_session(db, ME, "Safari on iOS", datetime.timedelta(days=30), now=day)
    db.execute(update(UserSession).where(UserSession.id == older).values(created_at=day - datetime.timedelta(hours=3)))  # same last_used, signed in earlier
    db.commit()

    assert [row.id for row in crud.list_sessions(db, ME)] == [newer, older]


def test_deleting_the_account_deletes_its_sign_ins_and_only_those(db):
    sign_in(db)
    sign_in(db)
    theirs = sign_in(db, OTHER)

    crud.delete_user(db, ME)

    assert count(db, ME) == 0 and db.get(UserSession, theirs) is not None


# ---- the combined read behind every request --------------------------------------------------------------------------------------------


def test_the_state_reports_the_sign_ins_last_use(db):
    sid = sign_in(db, when=NOW)

    state = crud.get_session_state(db, ME, sid)

    assert state is not None and state.session_last_used == NOW


@pytest.mark.parametrize("which", ["unknown", "none", "someone_elses"])
def test_the_state_finds_no_sign_in_for_a_wrong_id(db, which):
    theirs = sign_in(db, OTHER)
    wrong = {"unknown": "nope", "none": None, "someone_elses": theirs}[which]

    state = crud.get_session_state(db, ME, wrong)

    assert state is not None  # the user exists...
    assert state.session_last_used is None  # ...but this is not their sign-in


def test_the_state_of_an_unknown_user_is_none(db):
    assert crud.get_session_state(db, "nobody", "x") is None


# ---- the migration ---------------------------------------------------------------------------------------------------------------------


def _migration():
    path = next((Path(__file__).resolve().parents[2] / "alembic" / "versions").glob("*_add_user_sessions.py"))
    spec = importlib.util.spec_from_file_location("add_user_sessions", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_migration_builds_the_table_the_model_describes_and_undoes_it(tmp_path):
    """A SQLite FILE on purpose, like tests/db/test_last_seen.py; on PostgreSQL `alembic upgrade head` + `alembic check` (scripts/check.sh, CI) cover it."""
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE users (steamid VARCHAR PRIMARY KEY)"))
        with Operations.context(MigrationContext.configure(connection)):
            _migration().upgrade()
        inspector = sa.inspect(connection)
        columns = {c["name"]: c for c in inspector.get_columns("user_sessions")}
        assert set(columns) == {c.name for c in UserSession.__table__.columns}
        assert all(not c["nullable"] for c in columns.values())
        assert [i["column_names"] for i in inspector.get_indexes("user_sessions")] == [["steamid"]]
        assert [fk["referred_table"] for fk in inspector.get_foreign_keys("user_sessions")] == ["users"]
        with Operations.context(MigrationContext.configure(connection)):
            _migration().downgrade()
        assert "user_sessions" not in sa.inspect(connection).get_table_names()


def test_the_new_revision_follows_the_last_seen_one():
    assert _migration().down_revision == "b6e3a9d14c58"


def test_revoking_the_other_sessions_keeps_the_given_one_and_other_users(db):
    other = "76561198000000009"
    crud.get_or_create_user(db, other)
    keep = crud.create_session(db, ME, "Firefox on Linux", datetime.timedelta(days=30))
    crud.create_session(db, ME, "Chrome on Windows", datetime.timedelta(days=30))
    crud.create_session(db, ME, "Safari on iPhone", datetime.timedelta(days=30))
    theirs = crud.create_session(db, other, "Edge on Windows", datetime.timedelta(days=30))

    assert crud.revoke_other_sessions(db, ME, keep or "") == 2

    assert [row.id for row in crud.list_sessions(db, ME)] == [keep]
    assert [row.id for row in crud.list_sessions(db, other)] == [theirs]
    assert crud.revoke_other_sessions(db, ME, keep or "") == 0  # nothing left to sign out
    assert crud.revoke_other_sessions(db, ME, theirs or "") == 1  # an id that is not the user's keeps nothing of theirs
