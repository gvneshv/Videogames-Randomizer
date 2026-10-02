import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import crud
from app.db import Base
from app.steam_client import Game as SteamGame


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

    from app.models import UserGame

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
    from app.models import UserGame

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
    from app.models import UserGame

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
    from app.models import UserGame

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