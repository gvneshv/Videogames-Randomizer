"""The one-off SQLite -> PostgreSQL copy (scripts/copy_sqlite_to_postgres.py).

Both ends are SQLite files here, because the copy only uses generic SQLAlchemy Core and the suite runs without a server.
Under `pytest -p tests.pg_shim` ("in-memory" engines go to PostgreSQL) these tests use file databases and so stay on SQLite on purpose;
the PostgreSQL end of the script was run by hand against a real server (see docs/ARCHITECTURE.md, section 6).
"""

import datetime
import importlib.util
import pathlib

import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.exc import IntegrityError

from app.db.models import Game, User, UserGame
from app.db.session import Base

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "copy_sqlite_to_postgres.py"
_spec = importlib.util.spec_from_file_location("copy_sqlite_to_postgres", SCRIPT)
assert _spec is not None and _spec.loader is not None
copier = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(copier)

WHEN = datetime.datetime(2026, 10, 1, 12, 30, 15)


@pytest.fixture
def engines(tmp_path):
    source = create_engine(f"sqlite:///{tmp_path / 'source.db'}")
    target = create_engine(f"sqlite:///{tmp_path / 'target.db'}")
    # The target enforces foreign keys, as PostgreSQL does (SQLite ignores them unless asked).
    # Registered before the first connection is opened: a pooled connection made earlier would never get the pragma.
    event.listen(target, "connect", lambda dbapi_connection, _record: dbapi_connection.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(source)
    Base.metadata.create_all(target)
    yield source, target
    source.dispose()
    target.dispose()


def _fill_source(engine):
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["users"].insert(),
            {"steamid": "1", "created_at": WHEN, "persona_name": "Me", "last_synced_at": WHEN},
        )
        conn.execute(Base.metadata.tables["user_sessions"].insert(), {"id": "sid-1", "steamid": "1", "created_at": WHEN, "last_used": WHEN, "device": "Firefox on Linux"})
        conn.execute(Base.metadata.tables["games"].insert(), [{"appid": 10, "name": "Half-Life"}, {"appid": 20, "name": "Portal"}])
        conn.execute(
            Base.metadata.tables["user_games"].insert(),
            [
                {"steamid": "1", "appid": 10, "included_in_random": False, "completed": True, "added_at": WHEN},
                {"steamid": "1", "appid": 20, "included_in_random": True, "completed": False, "added_at": WHEN},
            ],
        )


def test_every_row_arrives_with_its_values(engines):
    source, target = engines
    _fill_source(source)

    copied = copier.copy_database(source, target)

    assert copied == {"users": 1, "games": 2, "user_games": 2, "user_sessions": 1}
    with target.connect() as conn:
        user = conn.execute(select(User.__table__)).mappings().one()
        assert user["persona_name"] == "Me" and user["created_at"] == WHEN
        flags = {r.appid: (r.included_in_random, r.completed) for r in conn.execute(select(UserGame.__table__))}
        assert flags == {10: (False, True), 20: (True, False)}
        assert {r.name for r in conn.execute(select(Game.__table__))} == {"Half-Life", "Portal"}
        sign_in = conn.execute(Base.metadata.tables["user_sessions"].select()).mappings().one()
        assert (sign_in["id"], sign_in["steamid"], sign_in["device"], sign_in["last_used"]) == ("sid-1", "1", "Firefox on Linux", WHEN)


def test_a_target_that_already_has_rows_is_refused_and_left_alone(engines):
    source, target = engines
    _fill_source(source)
    with target.begin() as conn:
        conn.execute(Base.metadata.tables["games"].insert(), {"appid": 99, "name": "Existing"})

    with pytest.raises(RuntimeError, match="already has 1 rows"):
        copier.copy_database(source, target)

    with target.connect() as conn:  # nothing was written, not even the tables before the offending one
        assert conn.scalar(text("select count(*) from users")) == 0
        assert conn.scalar(text("select count(*) from games")) == 1


def test_a_failure_halfway_leaves_the_target_empty(engines):
    """One transaction: if the last table fails, the tables copied before it must not stay behind."""
    source, target = engines
    _fill_source(source)
    with source.begin() as conn:  # SQLite does not enforce foreign keys by default, so the source may hold an orphan row
        conn.execute(text("insert into user_games (steamid, appid, included_in_random, completed, added_at) values ('1', 777, 1, 0, '2026-10-01 12:00:00')"))

    with pytest.raises(IntegrityError):
        copier.copy_database(source, target)

    with target.connect() as conn:
        assert conn.scalar(text("select count(*) from users")) == 0
        assert conn.scalar(text("select count(*) from games")) == 0


def test_main_rejects_a_missing_sqlite_file_instead_of_creating_one(tmp_path, capsys):
    with pytest.raises(SystemExit):
        copier.main(["--source", str(tmp_path / "nope.db"), "--target", "postgresql+psycopg://u:p@localhost/x"])
    assert not (tmp_path / "nope.db").exists()
    assert "not found" in capsys.readouterr().err


def test_main_rejects_a_non_postgres_target(tmp_path):
    with pytest.raises(SystemExit):
        copier.main(["--source", str(tmp_path / "a.db"), "--target", f"sqlite:///{tmp_path / 'b.db'}"])
