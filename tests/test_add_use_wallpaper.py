"""The migration that adds `users.use_wallpaper` (alembic/versions/*_add_use_wallpaper_to_users.py).

A SQLite FILE on purpose, like tests/test_drop_session_version.py; on PostgreSQL `alembic upgrade head` + `alembic check` (scripts/check.sh, CI) cover it.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def _migration():
    path = next((Path(__file__).resolve().parent.parent / "alembic" / "versions").glob("*_add_use_wallpaper_to_users.py"))
    spec = importlib.util.spec_from_file_location("add_use_wallpaper", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_existing_people_start_on_the_default_background_and_downgrading_drops_the_column(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE users (steamid VARCHAR PRIMARY KEY, persona_name VARCHAR)"))
        connection.execute(sa.text("INSERT INTO users (steamid, persona_name) VALUES ('1', 'Me')"))

        with Operations.context(MigrationContext.configure(connection)):
            _migration().upgrade()
        column = next(c for c in sa.inspect(connection).get_columns("users") if c["name"] == "use_wallpaper")
        assert not column["nullable"]
        assert not connection.execute(sa.text("SELECT use_wallpaper FROM users")).scalar_one()

        with Operations.context(MigrationContext.configure(connection)):
            _migration().downgrade()
        assert {c["name"] for c in sa.inspect(connection).get_columns("users")} == {"steamid", "persona_name"}


def test_the_revision_follows_the_one_that_dropped_the_session_counter():
    assert _migration().down_revision == "a9c3e7b25d41"
