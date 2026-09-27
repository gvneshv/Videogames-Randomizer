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
