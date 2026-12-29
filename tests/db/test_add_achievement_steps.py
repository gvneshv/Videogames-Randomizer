"""The migration that adds achievement steps and user_games.kept_at (alembic/versions/*_add_achievement_steps_and_kept_at.py).

A SQLite FILE on purpose, like tests/db/test_add_lock_in.py; on PostgreSQL `alembic upgrade head` + `alembic check` cover it.
"""

import datetime
import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

WHEN = datetime.datetime(2026, 12, 26, 12, 0, 0)


def _migration():
    path = next((Path(__file__).resolve().parents[2] / "alembic" / "versions").glob("*_add_achievement_steps_and_kept_at.py"))
    spec = importlib.util.spec_from_file_location("add_achievement_steps", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_held_badges_get_one_dated_row_per_step_up_to_the_held_one_and_nothing_is_remembered_as_kept(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE users (steamid VARCHAR PRIMARY KEY)"))
        connection.execute(sa.text("CREATE TABLE user_games (steamid VARCHAR, appid INTEGER)"))
        connection.execute(
            sa.text("CREATE TABLE user_achievements (steamid VARCHAR, key VARCHAR(32), tier INTEGER, earned_at DATETIME, seen_at DATETIME, PRIMARY KEY (steamid, key))")
        )
        connection.execute(sa.text("INSERT INTO users (steamid) VALUES ('1')"))
        connection.execute(sa.text("INSERT INTO user_games (steamid, appid) VALUES ('1', 10)"))
        connection.execute(
            sa.text("INSERT INTO user_achievements (steamid, key, tier, earned_at) VALUES ('1', 'kept', 3, :when), ('1', 'konami', 1, :when)"), {"when": WHEN.isoformat(sep=" ")}
        )

        with Operations.context(MigrationContext.configure(connection)):
            _migration().upgrade()
        rows = connection.execute(sa.text("SELECT key, tier, earned_at FROM user_achievement_steps ORDER BY key, tier")).all()
        assert [(row.key, row.tier) for row in rows] == [("kept", 1), ("kept", 2), ("kept", 3), ("konami", 1)]
        assert all(str(row.earned_at).startswith("2026-12-26 12:00:00") for row in rows)
        assert connection.execute(sa.text("SELECT kept_at FROM user_games")).scalar_one() is None

        with Operations.context(MigrationContext.configure(connection)):
            _migration().downgrade()
        assert "user_achievement_steps" not in sa.inspect(connection).get_table_names()
        assert {c["name"] for c in sa.inspect(connection).get_columns("user_games")} == {"steamid", "appid"}


def test_an_empty_table_upgrades_without_a_bulk_insert_of_nothing(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE users (steamid VARCHAR PRIMARY KEY)"))
        connection.execute(sa.text("CREATE TABLE user_games (steamid VARCHAR, appid INTEGER)"))
        connection.execute(sa.text("CREATE TABLE user_achievements (steamid VARCHAR, key VARCHAR(32), tier INTEGER, earned_at DATETIME, seen_at DATETIME)"))
        with Operations.context(MigrationContext.configure(connection)):
            _migration().upgrade()
        assert connection.execute(sa.text("SELECT count(*) FROM user_achievement_steps")).scalar_one() == 0


def test_the_revision_follows_the_one_that_added_achievements():
    assert _migration().down_revision == "d8b3f6a24e71"
