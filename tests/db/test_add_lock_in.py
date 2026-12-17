"""The migration that adds lock-in (alembic/versions/*_add_lock_in.py).

A SQLite FILE on purpose, like tests/db/test_add_use_wallpaper.py; on PostgreSQL `alembic upgrade head` + `alembic check` (scripts/check.sh, CI) cover it.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def _migration():
    path = next((Path(__file__).resolve().parents[2] / "alembic" / "versions").glob("*_add_lock_in.py"))
    spec = importlib.util.spec_from_file_location("add_lock_in", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_nobody_starts_locked_in_and_both_tallies_start_at_zero_and_downgrading_drops_the_columns(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE users (steamid VARCHAR PRIMARY KEY)"))
        connection.execute(sa.text("CREATE TABLE user_games (steamid VARCHAR, appid INTEGER)"))
        connection.execute(sa.text("INSERT INTO users (steamid) VALUES ('1')"))
        connection.execute(sa.text("INSERT INTO user_games (steamid, appid) VALUES ('1', 10)"))

        with Operations.context(MigrationContext.configure(connection)):
            _migration().upgrade()
        assert connection.execute(sa.text("SELECT promises_kept, promises_broken FROM users")).one() == (0, 0)
        assert connection.execute(sa.text("SELECT locked_at FROM user_games")).scalar_one() is None
        columns = {c["name"]: c for c in sa.inspect(connection).get_columns("users")}
        assert not columns["promises_kept"]["nullable"] and not columns["promises_broken"]["nullable"]

        with Operations.context(MigrationContext.configure(connection)):
            _migration().downgrade()
        assert {c["name"] for c in sa.inspect(connection).get_columns("users")} == {"steamid"}
        assert {c["name"] for c in sa.inspect(connection).get_columns("user_games")} == {"steamid", "appid"}


def test_the_revision_follows_the_one_that_added_the_card_info():
    assert _migration().down_revision == "b5f1d8e23a94"
