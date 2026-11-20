"""The migration that adds `wishlist_games`, `users.wishlist_fetched_at` and the price columns of `games` (alembic/versions/*_add_wishlist.py).

A SQLite FILE on purpose, like tests/db/test_add_folders.py; on PostgreSQL `alembic upgrade head` + `alembic check` cover it.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def _migration():
    path = next((Path(__file__).resolve().parents[2] / "alembic" / "versions").glob("*_add_wishlist.py"))
    spec = importlib.util.spec_from_file_location("add_wishlist", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _old_schema(connection):
    connection.execute(sa.text("CREATE TABLE users (steamid VARCHAR PRIMARY KEY)"))
    connection.execute(sa.text("CREATE TABLE games (appid INTEGER PRIMARY KEY, name VARCHAR NOT NULL)"))


def test_upgrade_adds_the_table_and_the_columns_and_downgrade_removes_them(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as connection:
        _old_schema(connection)
        connection.execute(sa.text("INSERT INTO users VALUES ('1')"))
        connection.execute(sa.text("INSERT INTO games VALUES (10, 'Half-Life')"))

        with Operations.context(MigrationContext.configure(connection)):
            _migration().upgrade()
        inspector = sa.inspect(connection)
        columns = {c["name"]: c for c in inspector.get_columns("wishlist_games")}
        assert set(columns) == {"steamid", "appid", "priority", "date_added", "included_in_pick"}
        assert columns["date_added"]["nullable"] is True and columns["priority"]["nullable"] is False
        assert inspector.get_pk_constraint("wishlist_games")["constrained_columns"] == ["steamid", "appid"]
        targets = {(fk["referred_table"], tuple(fk["referred_columns"])) for fk in inspector.get_foreign_keys("wishlist_games")}
        assert targets == {("users", ("steamid",)), ("games", ("appid",))}
        assert {"wishlist_fetched_at"} <= {c["name"] for c in inspector.get_columns("users")}
        assert {"price_usd_cents", "price_fetched_at"} <= {c["name"] for c in inspector.get_columns("games")}
        # Rows that were there before come through, and the new columns start empty ("never fetched", "no price known").
        assert connection.execute(sa.text("SELECT wishlist_fetched_at FROM users")).scalar_one() is None
        assert connection.execute(sa.text("SELECT name, price_usd_cents, price_fetched_at FROM games")).one() == ("Half-Life", None, None)

        with Operations.context(MigrationContext.configure(connection)):
            _migration().downgrade()
        inspector = sa.inspect(connection)
        assert "wishlist_games" not in inspector.get_table_names()
        assert [c["name"] for c in inspector.get_columns("users")] == ["steamid"]
        assert [c["name"] for c in inspector.get_columns("games")] == ["appid", "name"]


def test_a_new_ticked_default_applies_to_rows_written_without_it(tmp_path):
    """`included_in_pick` has a database default, so a row inserted by hand (or by a copy script) starts ticked."""
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as connection:
        _old_schema(connection)
        with Operations.context(MigrationContext.configure(connection)):
            _migration().upgrade()
        connection.execute(sa.text("INSERT INTO users (steamid) VALUES ('1')"))
        connection.execute(sa.text("INSERT INTO games (appid, name) VALUES (10, 'Half-Life')"))
        connection.execute(sa.text("INSERT INTO wishlist_games (steamid, appid, priority) VALUES ('1', 10, 0)"))
        assert connection.execute(sa.text("SELECT included_in_pick FROM wishlist_games")).scalar_one() in (1, True)


def test_the_revision_follows_the_folders_one():
    module = _migration()

    assert module.down_revision == "f6b2d8e4a713"
