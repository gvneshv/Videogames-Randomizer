"""Lock me in (crud): the one-game limit, how a lock ends (completed = kept; "break", hiding and Steam no longer listing it = broken)
and that nothing leaks between people."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import crud
from app.db.session import Base
from app.steam.client import Game as SteamGame

ME, OTHER = "steam1", "steam2"


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    for steamid in (ME, OTHER):
        crud.get_or_create_user(session, steamid)
        crud.upsert_owned_games(session, steamid, [SteamGame(appid=n, name=f"Game {n}") for n in (1, 2, 3)])
    try:
        yield session
    finally:
        session.close()


def locked(db, steamid=ME) -> list[int]:
    return [game.appid for game in crud.get_locked_games(db, steamid)]


def code_of(db, appid, steamid=ME) -> str:
    with pytest.raises(crud.LockError) as caught:
        crud.lock_in(db, steamid, appid)
    return caught.value.code


def test_a_game_can_be_locked_and_is_named(db):
    crud.lock_in(db, ME, 2)

    assert [(g.appid, g.name) for g in crud.get_locked_games(db, ME)] == [(2, "Game 2")]
    assert locked(db, OTHER) == []  # somebody else's library is untouched


def test_the_limit_is_enforced_by_the_statement_itself(db, monkeypatch):
    crud.lock_in(db, ME, 1)
    assert code_of(db, 2) == "lock_full" and locked(db) == [1]

    monkeypatch.setattr(crud, "MAX_LOCKED_GAMES", 2)  # raising the constant is the whole change
    crud.lock_in(db, ME, 2)
    assert locked(db) == [1, 2] and code_of(db, 3) == "lock_full"


def test_the_same_game_twice_says_so_and_does_not_use_a_second_place(db):
    crud.lock_in(db, ME, 1)

    assert code_of(db, 1) == "already_locked" and locked(db) == [1]


def test_a_game_that_is_not_there_or_is_done_cannot_be_locked(db):
    crud.set_completed(db, ME, [2], True)
    crud.set_hidden(db, ME, [3], True)

    assert code_of(db, 2) == "completed"
    assert code_of(db, 3) == "not_found"  # hidden: not a game the person sees
    assert code_of(db, 99) == "not_found"
    assert locked(db) == []


def test_a_game_of_somebody_else_cannot_be_locked_through_my_account(db):
    crud.upsert_owned_games(db, OTHER, [SteamGame(appid=7, name="Only theirs")])

    assert code_of(db, 7) == "not_found"
    assert locked(db, OTHER) == []


def test_completing_the_locked_game_is_a_kept_promise_and_frees_the_place(db):
    crud.lock_in(db, ME, 1)

    assert crud.release_kept(db, ME, [1, 2]) == [1]
    crud.set_completed(db, ME, [1, 2], True)

    assert locked(db) == [] and crud.get_promises(db, ME) == (1, 0)
    crud.lock_in(db, ME, 3)  # the place is free again


def test_completing_a_game_that_was_not_locked_counts_nothing(db):
    assert crud.release_kept(db, ME, [1]) == [] and crud.release_kept(db, ME, []) == []
    assert crud.get_promises(db, ME) == (0, 0)


def test_breaking_the_promise_frees_the_place_and_counts_as_broken(db):
    crud.lock_in(db, ME, 1)

    assert crud.break_lock(db, ME, 1) is True
    assert locked(db) == [] and crud.get_promises(db, ME) == (0, 1)
    assert crud.break_lock(db, ME, 1) is False and crud.get_promises(db, ME) == (0, 1)  # nothing to break twice


def test_hiding_a_locked_game_breaks_the_promise(db):
    crud.lock_in(db, ME, 1)

    assert crud.set_hidden(db, ME, [1], True) == 1
    assert locked(db) == [] and crud.get_promises(db, ME) == (0, 1)
    crud.set_hidden(db, ME, [1], False)
    assert locked(db) == [] and crud.get_promises(db, ME) == (0, 1)  # bringing it back neither brings the lock back nor counts again


def test_hiding_games_that_are_not_locked_counts_nothing_and_only_the_locked_one_counts(db):
    crud.lock_in(db, ME, 1)

    crud.set_hidden(db, ME, [2, 3], True)
    assert locked(db) == [1] and crud.get_promises(db, ME) == (0, 0)  # tidying up other games is not a violation
    crud.set_hidden(db, ME, [1, 2, 3], True)  # 2 and 3 are already hidden: still exactly one promise broken
    assert locked(db) == [] and crud.get_promises(db, ME) == (0, 1)


def test_hiding_a_game_again_cannot_break_the_same_promise_twice(db):
    crud.lock_in(db, ME, 1)
    crud.set_hidden(db, ME, [1], True)
    crud.set_hidden(db, ME, [1], True)

    assert crud.get_promises(db, ME) == (0, 1)


def test_hiding_my_locked_game_does_not_touch_somebody_elses_tally(db):
    crud.lock_in(db, ME, 1)
    crud.lock_in(db, OTHER, 1)

    crud.set_hidden(db, ME, [1], True)

    assert locked(db, OTHER) == [1] and crud.get_promises(db, OTHER) == (0, 0)


def test_a_sync_that_no_longer_finds_a_locked_game_breaks_the_promise(db):
    crud.lock_in(db, ME, 1)

    result = crud.sync_library(db, ME, [SteamGame(appid=n, name=f"Game {n}") for n in (2, 3)], max_share=1.0, free_allowance=5)

    assert (result.hidden, result.broken) == (1, 1)
    assert locked(db) == [] and crud.get_promises(db, ME) == (0, 1)


def test_a_sync_that_still_lists_the_locked_game_changes_nothing_about_the_promise(db):
    crud.lock_in(db, ME, 1)

    result = crud.sync_library(db, ME, [SteamGame(appid=n, name=f"Game {n}") for n in (1, 2)], max_share=1.0, free_allowance=5)

    assert (result.hidden, result.broken) == (1, 0)  # game 3 went, the locked game 1 did not
    assert locked(db) == [1] and crud.get_promises(db, ME) == (0, 0)


def test_a_sync_that_hides_nothing_because_of_the_guard_keeps_the_lock(db):
    crud.lock_in(db, ME, 1)

    result = crud.sync_library(db, ME, [SteamGame(appid=2, name="Game 2")], max_share=0.1, free_allowance=0)

    assert result.skipped == "threshold" and result.broken == 0
    assert locked(db) == [1] and crud.get_promises(db, ME) == (0, 0)  # a refused hide is not a violation


def test_the_tallies_are_per_person(db):
    crud.lock_in(db, ME, 1)
    crud.break_lock(db, ME, 1)

    assert crud.get_promises(db, ME) == (0, 1) and crud.get_promises(db, OTHER) == (0, 0)
    assert crud.get_promises(db, "nobody") == (0, 0)


def test_a_locked_game_is_out_of_the_pool_until_the_promise_ends_and_keeps_its_tick(db):
    """With a limit above one the pick may still run, and it must not offer the game the person already chose."""
    crud.lock_in(db, ME, 2)

    assert sorted(g.appid for g in crud.get_user_games(db, ME, included_only=True)) == [1, 3]
    assert crud.count_included(db, ME) == 2
    assert len(crud.get_user_games(db, ME)) == 3  # it is still in the library

    crud.break_lock(db, ME, 2)
    assert sorted(g.appid for g in crud.get_user_games(db, ME, included_only=True)) == [1, 2, 3]  # back, still ticked


def test_completing_several_locked_games_at_once_counts_each_promise(db, monkeypatch):
    monkeypatch.setattr(crud, "MAX_LOCKED_GAMES", 3)
    for appid in (1, 2, 3):
        crud.lock_in(db, ME, appid)

    assert crud.release_kept(db, ME, [1, 2, 3]) == [1, 2, 3]
    assert crud.get_promises(db, ME) == (3, 0)