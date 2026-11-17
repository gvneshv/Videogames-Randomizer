"""Completed games: they leave the random pool whatever their tick, but stay in the list and on the wallpaper (docs/ARCHITECTURE.md)."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import crud
from app.db.models import UserGame
from app.db.session import Base
from app.steam.client import Game as SteamGame

ME = "steam1"


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    crud.get_or_create_user(session, ME)
    crud.upsert_owned_games(session, ME, [SteamGame(appid=n, name=f"Game {n}") for n in (1, 2, 3)])
    try:
        yield session
    finally:
        session.close()


def pool(db) -> list[int]:
    return sorted(g.appid for g in crud.get_user_games(db, ME, included_only=True))


def test_a_completed_game_leaves_the_pool_and_the_pool_count(db):
    assert crud.set_completed(db, ME, [2], True) == 1

    assert pool(db) == [1, 3]
    assert crud.count_included(db, ME) == 2


def test_a_completed_game_stays_in_the_list_and_for_the_wallpaper(db):
    crud.set_completed(db, ME, [2], True)

    assert [g.appid for g, _ in crud.get_user_library(db, ME)] == [1, 2, 3]
    assert sorted(crud.get_owned_appids(db, ME)) == [1, 2, 3]
    assert crud.get_completed_appids(db, ME) == {2}


def test_completed_wins_over_the_tick_and_does_not_change_it(db):
    crud.set_completed(db, ME, [1], True)

    assert 1 not in pool(db)  # still ticked, still out
    assert db.get(UserGame, (ME, 1)).included_in_random is True


def test_uncompleting_puts_the_game_back_exactly_as_it_was(db):
    crud.set_included(db, ME, [3], False)
    crud.set_completed(db, ME, [1, 3], True)
    crud.set_completed(db, ME, [1, 3], False)

    assert pool(db) == [1, 2]  # 3 was unticked before and still is


def test_a_hidden_completed_game_is_not_reported_as_completed(db):
    crud.set_completed(db, ME, [2], True)
    crud.set_hidden(db, ME, [2], True)

    assert crud.get_completed_appids(db, ME) == set()


def test_set_completed_only_touches_this_users_rows_and_ignores_nothing(db):
    crud.get_or_create_user(db, "steam2")
    crud.upsert_owned_games(db, "steam2", [SteamGame(appid=1, name="Game 1")])

    assert crud.set_completed(db, "steam2", [1], True) == 1
    assert crud.set_completed(db, ME, [999], True) == 0
    assert crud.set_completed(db, ME, [], True) == 0
    assert pool(db) == [1, 2, 3]


def test_a_sync_keeps_the_completed_flag(db):
    crud.set_completed(db, ME, [2], True)

    crud.sync_library(db, ME, [SteamGame(appid=n, name=f"Game {n}") for n in (1, 2, 3)], max_share=0.5, free_allowance=10)

    assert crud.get_completed_appids(db, ME) == {2}
