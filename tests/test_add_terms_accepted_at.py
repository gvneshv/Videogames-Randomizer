"""The migration that adds `users.terms_accepted_at` (alembic/versions/*_add_terms_accepted_at_to_users.py).

A SQLite FILE on purpose, like tests/test_add_use_wallpaper.py; on PostgreSQL `alembic upgrade head` + `alembic check` cover it.
"""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def _migration():
    path = next((Path(__file__).resolve().parent.parent / "alembic" / "versions").glob("*_add_terms_accepted_at_to_users.py"))
    spec = importlib.util.spec_from_file_location("add_terms_accepted_at", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_nobody_is_given_an_acceptance_they_never_made_and_downgrading_drops_the_column(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE users (steamid VARCHAR PRIMARY KEY)"))
        connection.execute(sa.text("INSERT INTO users (steamid) VALUES ('1')"))

        with Operations.context(MigrationContext.configure(connection)):
            _migration().upgrade()
        column = next(c for c in sa.inspect(connection).get_columns("users") if c["name"] == "terms_accepted_at")
        assert column["nullable"]
        assert connection.execute(sa.text("SELECT terms_accepted_at FROM users")).scalar_one() is None

        with Operations.context(MigrationContext.configure(connection)):
            _migration().downgrade()
        assert {c["name"] for c in sa.inspect(connection).get_columns("users")} == {"steamid"}


def test_the_revision_follows_the_wallpaper_one():
    assert _migration().down_revision == "c4f8a2d96b17"
