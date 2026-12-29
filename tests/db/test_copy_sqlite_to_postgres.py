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

from app.db.models import Folder, FolderGame, Game, User, UserGame, WishlistGame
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
        # A folder holding a game, and one that is empty: the membership points at the person's `user_games` row, so it has to arrive after it.
        conn.execute(Base.metadata.tables["folders"].insert(), [{"id": 7, "steamid": "1", "name": "Co-op", "created_at": WHEN}, {"id": 9, "steamid": "1", "name": "Empty", "created_at": WHEN}])
        conn.execute(Base.metadata.tables["folder_games"].insert(), {"folder_id": 7, "appid": 10, "steamid": "1", "added_at": WHEN})
        # A wishlist game the person does not own: it points at `games` and `users` only, never at `user_games`.
        conn.execute(Base.metadata.tables["games"].insert(), {"appid": 30, "name": "Wanted", "price_usd_cents": 999, "price_fetched_at": WHEN})
        conn.execute(Base.metadata.tables["wishlist_games"].insert(), {"steamid": "1", "appid": 30, "priority": 2, "date_added": WHEN, "included_in_pick": False})
        # The card's cache: a JSON list column has to survive the trip between the two databases, not only plain columns.
        conn.execute(Base.metadata.tables["game_details"].insert(), {"appid": 10, "short_description": "Crowbar.", "release_date": WHEN, "windows": True, "mac": False, "linux": True, "deck_category": 3,
                                                                     "protondb_tier": "platinum", "screenshots": ["steam/apps/10/ss_a.jpg?t=1", "steam/apps/10/ss_b.jpg?t=1"], "tag_ids": [19, 1685], "fetched_at": WHEN})
        conn.execute(Base.metadata.tables["game_content_flags"].insert(), [{"appid": 10, "topic_id": 165, "yes": 5, "no": 1, "ddd_item_id": 77, "fetched_at": WHEN}, {"appid": 10, "topic_id": 214, "yes": 0, "no": 0, "ddd_item_id": 77, "fetched_at": WHEN}])
        conn.execute(Base.metadata.tables["user_achievements"].insert(), {"steamid": "1", "key": "kept", "tier": 4, "earned_at": WHEN, "seen_at": None})
        conn.execute(Base.metadata.tables["user_achievement_steps"].insert(), {"steamid": "1", "key": "kept", "tier": 3, "earned_at": WHEN})
        conn.execute(Base.metadata.tables["steam_tags"].insert(), [{"tagid": 19, "name": "Action"}, {"tagid": 1685, "name": "Co-op"}])


def test_every_row_arrives_with_its_values(engines):
    source, target = engines
    _fill_source(source)

    copied = copier.copy_database(source, target)

    assert copied == {"users": 1, "games": 3, "user_games": 2, "user_sessions": 1, "folders": 2, "folder_games": 1, "wishlist_games": 1, "game_details": 1, "game_content_flags": 2, "steam_tags": 2, "user_achievements": 1, "user_achievement_steps": 1}
    with target.connect() as conn:
        user = conn.execute(select(User.__table__)).mappings().one()
        assert user["persona_name"] == "Me" and user["created_at"] == WHEN
        flags = {r.appid: (r.included_in_random, r.completed) for r in conn.execute(select(UserGame.__table__))}
        assert flags == {10: (False, True), 20: (True, False)}
        assert {r.name for r in conn.execute(select(Game.__table__))} == {"Half-Life", "Portal", "Wanted"}
        wished = conn.execute(select(WishlistGame.__table__)).one()
        assert (wished.steamid, wished.appid, wished.priority, wished.date_added, wished.included_in_pick) == ("1", 30, 2, WHEN, False)
        assert conn.execute(select(Game.__table__.c.price_usd_cents).where(Game.__table__.c.appid == 30)).scalar_one() == 999
        sign_in = conn.execute(Base.metadata.tables["user_sessions"].select()).mappings().one()
        assert (sign_in["id"], sign_in["steamid"], sign_in["device"], sign_in["last_used"]) == ("sid-1", "1", "Firefox on Linux", WHEN)
        assert {(r.id, r.name) for r in conn.execute(select(Folder.__table__))} == {(7, "Co-op"), (9, "Empty")}  # copied with their ids
        member = conn.execute(select(FolderGame.__table__)).one()
        assert (member.folder_id, member.appid, member.steamid) == (7, 10, "1")
        card = conn.execute(Base.metadata.tables["game_details"].select()).mappings().one()
        assert card["screenshots"] == ["steam/apps/10/ss_a.jpg?t=1", "steam/apps/10/ss_b.jpg?t=1"] and card["tag_ids"] == [19, 1685]
        flags_copied = {(r.topic_id, r.yes, r.no, r.ddd_item_id) for r in conn.execute(Base.metadata.tables["game_content_flags"].select())}
        assert flags_copied == {(165, 5, 1, 77), (214, 0, 0, 77)}
        step = conn.execute(Base.metadata.tables["user_achievement_steps"].select()).mappings().one()
        assert (step["steamid"], step["key"], step["tier"], step["earned_at"]) == ("1", "kept", 3, WHEN)
        badge = conn.execute(Base.metadata.tables["user_achievements"].select()).mappings().one()
        assert (badge["steamid"], badge["key"], badge["tier"], badge["earned_at"], badge["seen_at"]) == ("1", "kept", 4, WHEN, None)
        assert (card["linux"], card["mac"], card["deck_category"], card["protondb_tier"]) == (True, False, 3, "platinum")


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


# ---- the id counters (PostgreSQL only) --------------------------------------------------------------------------------------------------


class _RecordingConnection:
    """Stands in for a PostgreSQL connection: remembers the statements it was asked to run."""

    class dialect:  # noqa: N801 - mirrors the attribute name of a real connection
        name = "postgresql"

        class identifier_preparer:  # noqa: N801
            quote = staticmethod(lambda name: f'"{name}"')

    def __init__(self):
        self.statements: list[tuple[str, dict]] = []

    def execute(self, statement, params):
        self.statements.append((str(statement), params))


def test_the_id_counter_is_moved_past_the_copied_ids_for_a_table_with_one_integer_key():
    conn = _RecordingConnection()

    touched = copier.reset_sequences(conn, [Base.metadata.tables[name] for name in ("users", "games", "user_games", "folders", "folder_games")])

    # `games.appid` is one integer key too (it just has no counter, which setval(NULL) ignores); users, user_games and folder_games have a text or composite key.
    assert touched == ["games", "folders"]
    sql, params = conn.statements[-1]
    assert params == {"table": "folders", "column": "id"}
    assert 'pg_get_serial_sequence(:table, :column)' in sql and 'MAX("id") FROM "folders"' in sql and "IS NOT NULL" in sql


def test_other_databases_are_left_alone(engines):
    source, _ = engines
    with source.connect() as conn:
        assert copier.reset_sequences(conn, [Base.metadata.tables["folders"]]) == []
