"""The migration that adds `folders` and `folder_games` (alembic/versions/*_add_folders.py).

A SQLite FILE on purpose, like tests/db/test_add_terms_accepted_at.py; on PostgreSQL `alembic upgrade head` + `alembic check` cover it.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def _migration():
    path = next((Path(__file__).resolve().parents[2] / "alembic" / "versions").glob("*_add_folders.py"))
    spec = importlib.util.spec_from_file_location("add_folders", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_upgrade_creates_both_tables_with_their_keys_and_downgrade_removes_them(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE users (steamid VARCHAR PRIMARY KEY)"))
        connection.execute(sa.text("CREATE TABLE user_games (steamid VARCHAR, appid INTEGER, PRIMARY KEY (steamid, appid))"))

        with Operations.context(MigrationContext.configure(connection)):
            _migration().upgrade()
        inspector = sa.inspect(connection)
        assert {c["name"] for c in inspector.get_columns("folders")} == {"id", "steamid", "name", "created_at"}
        assert {c["name"] for c in inspector.get_columns("folder_games")} == {"folder_id", "appid", "steamid", "added_at"}
        assert [u["column_names"] for u in inspector.get_unique_constraints("folders")] == [["steamid", "name"]]
        assert inspector.get_pk_constraint("folder_games")["constrained_columns"] == ["folder_id", "appid"]
        targets = {(fk["referred_table"], tuple(fk["referred_columns"])) for fk in inspector.get_foreign_keys("folder_games")}
        assert targets == {("folders", ("id",)), ("user_games", ("steamid", "appid"))}

        with Operations.context(MigrationContext.configure(connection)):
            _migration().downgrade()
        assert {"folders", "folder_games"}.isdisjoint(sa.inspect(connection).get_table_names())


def test_the_revision_follows_the_hidden_games_one():
    module = _migration()

    assert module.down_revision == "e5a1c7d93b46"