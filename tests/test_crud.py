from typing import Any, cast

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import crud
from app.db.models import User, UserGame
from app.db.session import Base
from app.steam.client import Game as SteamGame


@pytest.fixture
def db():
    # StaticPool keeps a single connection alive for the whole in-memory DB,
    # since ":memory:" SQLite DBs are otherwise per-connection and would
    # disappear between statements.
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def test_get_or_create_user_is_idempotent(db):
    user1 = crud.get_or_create_user(db, "76561198000000001")
    user2 = crud.get_or_create_user(db, "76561198000000001")
    assert user1.steamid == user2.steamid


def test_upsert_owned_games_creates_rows(db):
    crud.get_or_create_user(db, "steam1")
    crud.upsert_owned_games(
        db, "steam1", [SteamGame(appid=10, name="Half-Life"), SteamGame(appid=20, name="Portal")]
    )
    games = crud.get_user_games(db, "steam1")
    assert {g.name for g in games} == {"Half-Life", "Portal"}


def test_upsert_owned_games_does_not_reset_existing_flags(db):
    """Re-syncing a library must not wipe a user's completed/excluded flags."""
    crud.get_or_create_user(db, "steam1")
    crud.upsert_owned_games(db, "steam1", [SteamGame(appid=10, name="Half-Life")])

    from app.db.models import UserGame

    user_game = db.get(UserGame, ("steam1", 10))
    user_game.included_in_random = False
    user_game.completed = True
    db.commit()

    # Re-sync the same game plus a new one.
    crud.upsert_owned_games(
        db, "steam1", [SteamGame(appid=10, name="Half-Life"), SteamGame(appid=20, name="Portal")]
    )

    user_game_after = db.get(UserGame, ("steam1", 10))
    assert user_game_after.included_in_random is False
    assert user_game_after.completed is True

    # The newly-seen game gets the defaults.
    new_user_game = db.get(UserGame, ("steam1", 20))
    assert new_user_game.included_in_random is True
    assert new_user_game.completed is False


def test_get_user_games_included_only_filters_excluded(db):
    from app.db.models import UserGame

    crud.get_or_create_user(db, "steam1")
    crud.upsert_owned_games(
        db, "steam1", [SteamGame(appid=10, name="Half-Life"), SteamGame(appid=20, name="Portal")]
    )
    db.get(UserGame, ("steam1", 20)).included_in_random = False
    db.commit()

    all_games = crud.get_user_games(db, "steam1")
    included_games = crud.get_user_games(db, "steam1", included_only=True)

    assert {g.name for g in all_games} == {"Half-Life", "Portal"}
    assert {g.name for g in included_games} == {"Half-Life"}


def test_get_user_library_returns_flags_sorted_case_insensitively(db):
    from app.db.models import UserGame

    crud.get_or_create_user(db, "steam1")
    crud.upsert_owned_games(
        db,
        "steam1",
        [SteamGame(appid=1, name="portal"), SteamGame(appid=2, name="Half-Life"), SteamGame(appid=3, name="Zelda")],
    )
    db.get(UserGame, ("steam1", 3)).included_in_random = False
    db.commit()

    library = crud.get_user_library(db, "steam1")

    assert [(game.name, included) for game, included in library] == [
        ("Half-Life", True),
        ("portal", True),
        ("Zelda", False),
    ]


def test_set_included_updates_only_the_given_users_rows(db):
    from app.db.models import UserGame

    for steamid in ("steam1", "steam2"):
        crud.get_or_create_user(db, steamid)
        crud.upsert_owned_games(db, steamid, [SteamGame(appid=10, name="Half-Life"), SteamGame(appid=20, name="Portal")])

    # appid 999 is not owned by steam1 and must simply match nothing.
    matched = crud.set_included(db, "steam1", [10, 999], included=False)

    assert matched == 1
    assert db.get(UserGame, ("steam1", 10)).included_in_random is False
    assert db.get(UserGame, ("steam1", 20)).included_in_random is True
    assert db.get(UserGame, ("steam2", 10)).included_in_random is True  # other user untouched


def test_set_included_with_no_appids_is_a_noop(db):
    crud.get_or_create_user(db, "steam1")
    assert crud.set_included(db, "steam1", [], included=False) == 0


def test_count_included(db):
    crud.get_or_create_user(db, "steam1")
    crud.upsert_owned_games(
        db, "steam1", [SteamGame(appid=10, name="Half-Life"), SteamGame(appid=20, name="Portal")]
    )
    assert crud.count_included(db, "steam1") == 2

    crud.set_included(db, "steam1", [20], included=False)
    assert crud.count_included(db, "steam1") == 1


def test_persona_name_roundtrip_and_update(db):
    crud.get_or_create_user(db, "steam1")
    assert crud.get_persona_name(db, "steam1") is None  # not fetched yet
    assert crud.get_persona_name(db, "unknown") is None

    crud.set_persona_name(db, "steam1", "Alex")
    crud.set_persona_name(db, "steam1", "Alex Renamed")  # people rename themselves; the latest value wins

    assert crud.get_persona_name(db, "steam1") == "Alex Renamed"


# ---- bulk upsert ------------------------------------------------------------------------------------------------------------------


def test_upsert_handles_more_games_than_one_insert_chunk(db):
    """Libraries bigger than crud._UPSERT_CHUNK are split across several INSERTs; none may be lost at a chunk boundary."""
    count = crud._UPSERT_CHUNK * 3 + 7
    crud.get_or_create_user(db, "steam1")

    crud.upsert_owned_games(db, "steam1", [SteamGame(appid=i, name=f"Game {i}") for i in range(1, count + 1)])

    assert len(crud.get_user_games(db, "steam1")) == count


def test_upsert_twice_creates_no_duplicates(db):
    crud.get_or_create_user(db, "steam1")
    games = [SteamGame(appid=i, name=f"Game {i}") for i in range(1, 400)]

    crud.upsert_owned_games(db, "steam1", games)
    crud.upsert_owned_games(db, "steam1", games)

    assert len(crud.get_user_games(db, "steam1")) == 399


def test_upsert_follows_a_steam_rename_but_keeps_flags(db):
    from app.db.models import Game, UserGame

    crud.get_or_create_user(db, "steam1")
    crud.upsert_owned_games(db, "steam1", [SteamGame(appid=10, name="Old Name")])
    crud.set_included(db, "steam1", [10], included=False)

    crud.upsert_owned_games(db, "steam1", [SteamGame(appid=10, name="New Name")])

    db.expire_all()
    assert db.get(Game, 10).name == "New Name"
    assert db.get(UserGame, ("steam1", 10)).included_in_random is False


def test_upsert_tolerates_a_repeated_appid_in_one_batch(db):
    """PostgreSQL rejects the same key twice in one ON CONFLICT insert, so duplicates are collapsed (last wins)."""
    crud.get_or_create_user(db, "steam1")

    crud.upsert_owned_games(db, "steam1", [SteamGame(appid=10, name="First"), SteamGame(appid=10, name="Second")])

    assert [g.name for g in crud.get_user_games(db, "steam1")] == ["Second"]


def test_upsert_of_an_empty_library_is_a_noop(db):
    crud.get_or_create_user(db, "steam1")
    crud.upsert_owned_games(db, "steam1", [])
    assert crud.get_user_games(db, "steam1") == []


def test_two_users_can_own_the_same_game(db):
    for steamid in ("steam1", "steam2"):
        crud.get_or_create_user(db, steamid)
        crud.upsert_owned_games(db, steamid, [SteamGame(appid=10, name="Half-Life")])

    assert len(crud.get_user_games(db, "steam1")) == 1
    assert len(crud.get_user_games(db, "steam2")) == 1


# ---- sync cooldown ----------------------------------------------------------------------------------------------------------------

from datetime import datetime, timedelta, timezone  # noqa: E402  (grouped with the tests that use them)

T0 = datetime(2026, 10, 6, 12, 0, 0)


def test_first_sync_is_granted(db):
    claim = crud.claim_sync(db, "steam1", 600, now=T0)

    assert claim.granted and claim.previous is None


def test_second_sync_inside_the_cooldown_is_refused_with_the_time_left(db):
    crud.claim_sync(db, "steam1", 600, now=T0)

    claim = crud.claim_sync(db, "steam1", 600, now=T0 + timedelta(seconds=100))

    assert not claim.granted
    assert claim.retry_after == 500


def test_sync_is_granted_again_once_the_cooldown_has_passed(db):
    crud.claim_sync(db, "steam1", 600, now=T0)

    assert crud.claim_sync(db, "steam1", 600, now=T0 + timedelta(seconds=599)).granted is False
    assert crud.claim_sync(db, "steam1", 600, now=T0 + timedelta(seconds=600)).granted is True


def test_the_cooldown_is_per_user(db):
    crud.claim_sync(db, "steam1", 600, now=T0)

    assert crud.claim_sync(db, "steam2", 600, now=T0).granted


def test_releasing_a_claim_lets_the_user_retry_at_once(db):
    claim = crud.claim_sync(db, "steam1", 600, now=T0)

    crud.release_sync_claim(db, "steam1", claim)

    assert crud.claim_sync(db, "steam1", 600, now=T0 + timedelta(seconds=1)).granted


def test_releasing_restores_the_previous_timestamp_not_just_null(db):
    """After a failed fetch the user is back exactly where they were, so an earlier successful fetch is still on record."""
    from app.db.models import User

    crud.claim_sync(db, "steam1", 600, now=T0)
    claim = crud.claim_sync(db, "steam1", 600, now=T0 + timedelta(seconds=700))
    assert db.get(User, "steam1").last_synced_at == T0 + timedelta(seconds=700)

    crud.release_sync_claim(db, "steam1", claim)

    db.expire_all()
    assert db.get(User, "steam1").last_synced_at == T0


def test_releasing_never_undoes_someone_elses_newer_claim(db):
    """Compare-and-set: a stale release (e.g. a slow failed request) must not reopen a cooldown another request has since taken."""
    from app.db.models import User

    stale = crud.claim_sync(db, "steam1", 600, now=T0)
    newer = crud.claim_sync(db, "steam1", 600, now=T0 + timedelta(seconds=700))
    assert newer.granted

    crud.release_sync_claim(db, "steam1", stale)

    db.expire_all()
    assert db.get(User, "steam1").last_synced_at == T0 + timedelta(seconds=700)


def test_releasing_a_refused_claim_does_nothing(db):
    from app.db.models import User

    crud.claim_sync(db, "steam1", 600, now=T0)
    refused = crud.claim_sync(db, "steam1", 600, now=T0 + timedelta(seconds=5))

    crud.release_sync_claim(db, "steam1", refused)

    db.expire_all()
    assert db.get(User, "steam1").last_synced_at == T0


# ---- session version --------------------------------------------------------------------------------------------------------------


def test_a_new_user_starts_at_session_version_zero(db):
    crud.get_or_create_user(db, "steam1")

    assert crud.get_session_version(db, "steam1") == 0


def test_the_session_version_of_an_unknown_user_is_none(db):
    assert crud.get_session_version(db, "nobody") is None


def test_bumping_raises_the_version_by_one_each_time(db):
    crud.get_or_create_user(db, "steam1")

    crud.bump_session_version(db, "steam1")
    assert crud.get_session_version(db, "steam1") == 1
    crud.bump_session_version(db, "steam1")
    assert crud.get_session_version(db, "steam1") == 2


def test_bumping_one_user_leaves_the_others_alone(db):
    crud.get_or_create_user(db, "steam1")
    crud.get_or_create_user(db, "steam2")

    crud.bump_session_version(db, "steam1")

    assert crud.get_session_version(db, "steam2") == 0


def test_bumping_an_unknown_user_does_not_create_one(db):
    crud.bump_session_version(db, "nobody")

    assert crud.get_session_version(db, "nobody") is None


def test_the_version_is_read_from_the_database_not_from_a_cached_user(db):
    """A bump made through another connection must be visible at once, even if this session still holds the User object."""
    user = crud.get_or_create_user(db, "steam1")
    assert user.session_version == 0

    crud.bump_session_version(db, "steam1")  # the Core UPDATE does not refresh `user`

    assert crud.get_session_version(db, "steam1") == 1


@pytest.mark.parametrize("column", [User.__table__.c.created_at, UserGame.__table__.c.added_at], ids=["users.created_at", "user_games.added_at"])
def test_timestamp_defaults_are_naive_utc(column):
    """The defaults must be naive UTC: PostgreSQL shifts a timezone-aware value by the server's UTC offset on its way into a naive column.

    Reading the stored value back through SQLite cannot catch this (SQLite drops the offset without converting), so the default callable itself is checked. `ColumnDefault.arg` wraps the plain function in one that takes an execution context, which it ignores.
    """
    default = cast(Any, column.default)
    value = default.arg(None)
    assert value.tzinfo is None
    assert abs(value - datetime.now(timezone.utc).replace(tzinfo=None)) < timedelta(seconds=5)