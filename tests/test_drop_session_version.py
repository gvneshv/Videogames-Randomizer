"""The migration that drops `users.session_version` (alembic/versions/*_drop_session_version_from_users.py).

Since the devices list, a login is its `user_sessions` row and nothing else, so the old per-user counter decides nothing.
A SQLite FILE on purpose, like tests/test_user_sessions.py; on PostgreSQL `alembic upgrade head` + `alembic check` (scripts/check.sh, CI) cover it.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.db.models import User


def _migration():
    path = next((Path(__file__).resolve().parent.parent / "alembic" / "versions").glob("*_drop_session_version_from_users.py"))
    spec = importlib.util.spec_from_file_location("drop_session_version", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_column_goes_and_the_rows_stay_and_downgrading_brings_it_back_at_zero(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE users (steamid VARCHAR PRIMARY KEY, persona_name VARCHAR, session_version INTEGER NOT NULL DEFAULT 0)"))
        connection.execute(sa.text("INSERT INTO users (steamid, persona_name, session_version) VALUES ('1', 'Me', 4)"))

        with Operations.context(MigrationContext.configure(connection)):
            _migration().upgrade()
        assert {c["name"] for c in sa.inspect(connection).get_columns("users")} == {"steamid", "persona_name"}
        assert connection.execute(sa.text("SELECT steamid, persona_name FROM users")).all() == [("1", "Me")]

        with Operations.context(MigrationContext.configure(connection)):
            _migration().downgrade()
        column = next(c for c in sa.inspect(connection).get_columns("users") if c["name"] == "session_version")
        assert not column["nullable"]
        assert connection.execute(sa.text("SELECT session_version FROM users")).scalar_one() == 0


def test_the_models_no_longer_have_the_column():
    assert "session_version" not in {c.name for c in User.__table__.columns}


def test_the_revision_follows_the_user_sessions_one():
    assert _migration().down_revision == "d7a2f5c9e813"
