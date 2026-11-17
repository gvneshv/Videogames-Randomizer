"""Hidden games at the database level: the two states, what each read does with them, and the guards on the sync that hides.

The rules (docs/ARCHITECTURE.md, section 8): a hidden game is never deleted and keeps its flags; only the person brings it back; a sync never un-hides.
"""

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import crud
from app.db.models import Game, UserGame
from app.db.session import Base
from app.steam.client import Game as SteamGame

ME = "steam1"
# The guard settings the route passes (config defaults); written out so a change of default does not silently change what these tests mean.
GUARD = {"max_share": 0.5, "free_allowance": 10}


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def library(count: int) -> list[SteamGame]:
    return [SteamGame(appid=n, name=f"Game {n:03}") for n in range(1, count + 1)]


def synced(db, count: int):
    crud.get_or_create_user(db, ME)
    crud.sync_library(db, ME, library(count), **GUARD)


def visible_ids(db) -> list[int]:
    return sorted(game.appid for game, _ in crud.get_user_library(db, ME))


# ---- hiding and un-hiding by hand --------------------------------------------------------------------------------------------------------


def test_a_hidden_game_leaves_the_library_the_pool_the_counts_and_the_wallpaper_list(db):
    synced(db, 3)

    assert crud.set_hidden(db, ME, [2], True) == 1

    assert visible_ids(db) == [1, 3]
    assert [g.appid for g in crud.get_user_games(db, ME)] == [1, 3]
    assert [g.appid for g in crud.get_user_games(db, ME, included_only=True)] == [1, 3]
    assert sorted(crud.get_owned_appids(db, ME)) == [1, 3]
    assert crud.count_included(db, ME) == 2
    assert crud.count_visible(db, ME) == 2


def test_hiding_deletes_nothing_and_unhiding_restores_the_flags_untouched(db):
    synced(db, 2)
    crud.set_included(db, ME, [1], False)
    row = db.get(UserGame, (ME, 1))
    row.completed = True
    db.commit()

    crud.set_hidden(db, ME, [1], True)
    assert db.get(UserGame, (ME, 1)) is not None
    assert db.get(Game, 1) is not None
    crud.set_hidden(db, ME, [1], False)

    db.expire_all()
    back = db.get(UserGame, (ME, 1))
    assert (back.hidden, back.included_in_random, back.completed) == (False, False, True)


def test_hidden_games_are_listed_by_name_case_insensitively(db):
    crud.get_or_create_user(db, ME)
    crud.upsert_owned_games(db, ME, [SteamGame(appid=1, name="zelda"), SteamGame(appid=2, name="Alpha"), SteamGame(appid=3, name="beta")])
    crud.set_hidden(db, ME, [1, 2, 3], True)

    assert [g.name for g in crud.get_hidden_games(db, ME)] == ["Alpha", "beta", "zelda"]


def test_set_hidden_only_touches_the_given_users_rows(db):
    synced(db, 2)
    crud.get_or_create_user(db, "steam2")
    crud.upsert_owned_games(db, "steam2", library(2))

    assert crud.set_hidden(db, "steam2", [1], True) == 1
    assert crud.set_hidden(db, ME, [999], True) == 0  # a game this person does not own matches nothing

    assert visible_ids(db) == [1, 2]


def test_set_hidden_with_no_appids_is_a_noop(db):
    synced(db, 1)
    assert crud.set_hidden(db, ME, [], True) == 0


def test_unhide_all_returns_how_many_came_back_and_only_for_this_user(db):
    synced(db, 3)
    crud.get_or_create_user(db, "steam2")
    crud.upsert_owned_games(db, "steam2", library(1))
    crud.set_hidden(db, ME, [1, 2], True)
    crud.set_hidden(db, "steam2", [1], True)

    assert crud.unhide_all(db, ME) == 2

    assert visible_ids(db) == [1, 2, 3]
    assert [g.appid for g in crud.get_hidden_games(db, "steam2")] == [1]


# ---- the sync that hides -----------------------------------------------------------------------------------------------------------------


def test_a_sync_hides_a_game_steam_no_longer_lists_and_reports_it(db):
    synced(db, 5)

    result = crud.sync_library(db, ME, library(5)[:4], **GUARD)

    assert (result.hidden, result.skipped) == (1, None)
    assert visible_ids(db) == [1, 2, 3, 4]
    assert [g.appid for g in crud.get_hidden_games(db, ME)] == [5]


def test_a_sync_that_changes_nothing_reports_nothing(db):
    synced(db, 5)
    result = crud.sync_library(db, ME, library(5), **GUARD)
    assert (result.hidden, result.skipped) == (0, None)


def test_a_sync_never_unhides_a_game_the_person_hid_even_though_steam_still_lists_it(db):
    synced(db, 3)
    crud.set_hidden(db, ME, [2], True)

    crud.sync_library(db, ME, library(3), **GUARD)

    assert visible_ids(db) == [1, 3]


def test_a_game_that_comes_back_to_steam_stays_hidden_until_the_person_unhides_it(db):
    synced(db, 5)
    crud.sync_library(db, ME, library(5)[:4], **GUARD)

    crud.sync_library(db, ME, library(5), **GUARD)

    assert 5 not in visible_ids(db)


def test_an_empty_steam_answer_hides_nothing_whatever_the_size_of_the_library(db):
    synced(db, 3)

    result = crud.sync_library(db, ME, [], **GUARD)

    assert (result.hidden, result.skipped) == (0, "empty")
    assert visible_ids(db) == [1, 2, 3]


def test_a_small_library_may_lose_a_game_even_when_that_is_over_the_share(db):
    synced(db, 2)

    result = crud.sync_library(db, ME, library(2)[:1], **GUARD)  # 1 of 2 = 50 %, within the free allowance

    assert result.hidden == 1


def test_the_allowance_ends_where_documented_and_the_share_then_decides(db):
    # 100 visible games: up to max(10, 50) = 50 may go; 51 may not.
    synced(db, 100)
    refused = crud.sync_library(db, ME, library(100)[:49], **GUARD)  # 51 gone
    assert (refused.hidden, refused.skipped) == (0, "threshold")
    assert len(visible_ids(db)) == 100

    allowed = crud.sync_library(db, ME, library(100)[:50], **GUARD)  # 50 gone
    assert allowed.hidden == 50
    assert len(visible_ids(db)) == 50


def test_a_refused_hide_still_adds_the_new_games(db):
    synced(db, 100)

    result = crud.sync_library(db, ME, library(100)[:10] + [SteamGame(appid=500, name="New")], **GUARD)

    assert result.skipped == "threshold"
    assert 500 in visible_ids(db)
    assert len(visible_ids(db)) == 101


def test_the_share_counts_visible_games_only(db):
    synced(db, 100)
    crud.set_hidden(db, ME, list(range(1, 81)), True)  # 20 visible: the limit is max(10, 10) = 10

    over = crud.sync_library(db, ME, library(100)[:80] + library(100)[89:], **GUARD)  # 80 hidden + keeps 90..100: 81..89 gone = 9? check below
    assert over.hidden == 9  # 9 <= 10: allowed

    again = crud.sync_library(db, ME, library(100)[:80], **GUARD)  # the remaining 11 visible ones (90..100) all gone: 11 > 10 -> refused
    assert (again.hidden, again.skipped) == (0, "threshold")


def test_a_sync_hides_only_this_users_games(db):
    synced(db, 5)
    crud.get_or_create_user(db, "steam2")
    crud.sync_library(db, "steam2", library(5), **GUARD)

    crud.sync_library(db, ME, library(5)[:4], **GUARD)

    assert [g.appid for g in crud.get_user_games(db, "steam2")].count(5) == 1


def test_a_big_library_is_hidden_in_chunks_without_error(db):
    synced(db, 1000)
    # 400 gone of 1000: over the chunk size (150), under the 50 % limit.
    result = crud.sync_library(db, ME, library(1000)[:600], **GUARD)
    assert result.hidden == 400
    assert db.scalar(select(UserGame).where(UserGame.hidden.is_(True)).limit(1)) is not None
