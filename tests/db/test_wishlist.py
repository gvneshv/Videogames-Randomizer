"""The wishlist at the database level: what a fetch stores, what it keeps and drops, the cap, the ticks, the cooldown, and deleting an account.

The rules (docs/ARCHITECTURE.md, section 8):
the stored list mirrors Steam's, the person's ticks survive a re-fetch, and hiding or un-hiding a library game never moves a game on or off the wishlist.
"""

import datetime

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import crud
from app.db.models import Game, User, UserGame, WishlistGame
from app.db.session import Base
from app.steam.client import Game as SteamGame
from app.steam.client import StoreItem, WishlistEntry

ME = "steam1"
OTHER = "steam2"
CAP = 1000


def day(n: int) -> datetime.datetime:
    return datetime.datetime(2026, 1, 1) + datetime.timedelta(days=n)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    for steamid in (ME, OTHER):
        crud.get_or_create_user(session, steamid)
    try:
        yield session
    finally:
        session.close()


def entry(appid, priority=0, added=None):
    return WishlistEntry(appid, priority, added or day(appid))


def item(appid, name=None, cents=None):
    return StoreItem(appid, name if name is not None else f"Game {appid}", cents)


def sync(db, entries, items=None, steamid=ME, cap=CAP):
    return crud.sync_wishlist(db, steamid, entries, items if items is not None else [item(e.appid) for e in entries], cap=cap)


def names(db, steamid=ME):
    return [row.name for row in crud.get_wishlist_games(db, steamid)]


def stored(db, steamid=ME) -> dict[int, WishlistGame]:
    return {row.appid: row for row in db.scalars(select(WishlistGame).where(WishlistGame.steamid == steamid))}


# ---- what a fetch stores -------------------------------------------------------------------------------------------------------------


def test_a_first_fetch_stores_the_games_with_names_prices_and_everything_ticked(db):
    result = sync(db, [entry(10, priority=2), entry(20)], [item(10, "Half-Life", 999), item(20, "Portal", None)])

    assert (result.count, result.added, result.removed, result.truncated) == (2, 2, 0, False)
    rows = crud.get_wishlist_games(db, ME)
    assert [r.name for r in rows] == ["Half-Life", "Portal"]  # alphabetical
    assert [(r.appid, r.priority, r.date_added, r.included_in_pick, r.price_usd_cents) for r in rows] == [
        (10, 2, day(10), True, 999),
        (20, 0, day(20), True, None),
    ]
    assert db.get(Game, 10).price_fetched_at is not None  # type: ignore[union-attr]


def test_the_list_is_alphabetical_ignoring_case_and_script(db):
    sync(db, [entry(1), entry(2), entry(3), entry(4)], [item(1, "banana"), item(2, "Apple"), item(3, "Ведьмак"), item(4, "Cherry")])
    assert names(db) == ["Apple", "banana", "Cherry", "Ведьмак"]


def test_an_empty_wishlist_stores_nothing_and_is_not_an_error(db):
    result = sync(db, [], [])
    assert (result.count, result.added, result.removed) == (0, 0, 0) and crud.get_wishlist_games(db, ME) == []


# ---- a fetch again ---------------------------------------------------------------------------------------------------------------------


def test_a_fetch_again_keeps_the_persons_ticks(db):
    sync(db, [entry(10), entry(20)])
    crud.set_wishlist_ticks(db, ME, [10], False)

    sync(db, [entry(10), entry(20)])

    assert {a: row.included_in_pick for a, row in stored(db).items()} == {10: False, 20: True}


def test_a_tick_survives_a_fetch_that_also_changes_the_row(db):
    """The upsert rewrites a row only when Steam's values changed, so a re-fetch of identical rows (the test above) cannot show a tick being reset: this one can."""
    sync(db, [entry(10, priority=0, added=day(1)), entry(20)])
    crud.set_wishlist_ticks(db, ME, [10], False)

    sync(db, [entry(10, priority=4, added=day(8)), entry(20)])

    row = stored(db)[10]
    assert (row.priority, row.date_added, row.included_in_pick) == (4, day(8), False)


def test_a_fetch_again_refreshes_priority_and_date_and_counts_only_real_changes(db):
    sync(db, [entry(10, priority=0, added=day(1))])

    result = sync(db, [entry(10, priority=5, added=day(9))])

    row = stored(db)[10]
    assert (row.priority, row.date_added) == (5, day(9)) and (result.added, result.removed) == (0, 0)


def test_games_steam_no_longer_lists_are_dropped_and_new_ones_added(db):
    sync(db, [entry(10), entry(20)])

    result = sync(db, [entry(20), entry(30)])

    assert set(stored(db)) == {20, 30} and (result.count, result.added, result.removed) == (2, 1, 1)
    assert db.get(Game, 10) is not None  # the shared name stays: `games` holds nothing personal


def test_a_wishlist_emptied_on_steam_is_emptied_here_and_comes_back_on_the_next_fetch(db):
    sync(db, [entry(10), entry(20)])

    result = sync(db, [], [])

    assert stored(db) == {} and result.removed == 2
    sync(db, [entry(10)])
    assert set(stored(db)) == {10}


def test_a_repeated_appid_counts_once(db):
    sync(db, [entry(10, priority=1), entry(10, priority=7)])
    assert stored(db)[10].priority == 1 and db.scalar(select(func.count()).select_from(WishlistGame)) == 1


# ---- names and prices in the shared table -------------------------------------------------------------------------------------------


def test_a_game_steam_does_not_name_gets_a_placeholder_that_a_real_name_replaces(db):
    sync(db, [entry(10)], [StoreItem(10, None, None)])
    assert names(db) == ["App 10"]

    sync(db, [entry(10)], [item(10, "Half-Life")])
    assert names(db) == ["Half-Life"]


def test_a_placeholder_never_overwrites_a_real_name(db):
    crud.upsert_owned_games(db, ME, [SteamGame(appid=10, name="Half-Life")])

    sync(db, [entry(10)], [StoreItem(10, None, None)])  # the store answered, but without a name
    sync(db, [entry(10)], [])  # the store did not answer for it at all

    assert db.get(Game, 10).name == "Half-Life"  # type: ignore[union-attr]


def test_a_new_name_from_the_store_is_stored(db):
    sync(db, [entry(10)], [item(10, "Old Name")])
    sync(db, [entry(10)], [item(10, "New Name")])
    assert names(db) == ["New Name"]


def test_a_price_is_replaced_even_by_none_but_left_alone_when_the_store_said_nothing(db):
    sync(db, [entry(10), entry(20)], [item(10, cents=999), item(20, cents=500)])

    sync(db, [entry(10), entry(20)], [item(10, cents=None)])  # 10 became free, nothing came back for 20

    assert db.get(Game, 10).price_usd_cents is None and db.get(Game, 20).price_usd_cents == 500  # type: ignore[union-attr]


def test_the_price_belongs_to_the_game_not_the_person(db):
    sync(db, [entry(10)], [item(10, cents=999)])
    sync(db, [entry(10)], [item(10, cents=1999)], steamid=OTHER)
    assert {row.price_usd_cents for row in crud.get_wishlist_games(db, ME)} == {1999}  # one row per game, shared: the last answer wins


# ---- the cap ---------------------------------------------------------------------------------------------------------------------------


def test_over_the_cap_the_newest_games_are_kept_and_the_result_says_so(db):
    entries = [entry(n) for n in range(1, 6)]  # appid n was added on day n

    result = sync(db, entries, cap=3)

    assert set(stored(db)) == {3, 4, 5} and result.truncated is True and result.count == 3
    assert db.get(Game, 1) is None  # nothing is stored for the games that did not fit, not even a name


def test_the_games_kept_do_not_depend_on_the_order_steam_lists_them_in(db):
    entries = [entry(n) for n in range(1, 6)]
    sync(db, entries, cap=3)
    first = set(stored(db))
    sync(db, list(reversed(entries)), cap=3)
    assert set(stored(db)) == first


def test_a_game_without_a_date_is_the_first_to_go_and_equal_dates_break_by_appid(db):
    same = day(5)
    entries = [WishlistEntry(1, 0, None), WishlistEntry(2, 0, same), WishlistEntry(3, 0, same), WishlistEntry(4, 0, same)]

    kept, truncated = crud.limit_wishlist(entries, 3)

    assert [e.appid for e in kept] == [4, 3, 2] and truncated is True


def test_exactly_the_cap_is_not_truncated_and_limiting_twice_changes_nothing():
    entries = [entry(n) for n in range(1, 4)]
    kept, truncated = crud.limit_wishlist(entries, 3)
    assert len(kept) == 3 and truncated is False
    assert crud.limit_wishlist(kept, 3) == (kept, False)


def test_a_lower_cap_than_before_drops_the_surplus(db):
    sync(db, [entry(n) for n in range(1, 5)])
    result = sync(db, [entry(n) for n in range(1, 5)], cap=2)
    assert set(stored(db)) == {3, 4} and result.removed == 2 and result.truncated is True


def test_a_long_wishlist_is_stored_in_chunks_without_trouble(db):
    """More rows than one INSERT statement takes (crud._UPSERT_CHUNK), so the chunking runs for real."""
    entries = [entry(n) for n in range(1, 401)]
    result = sync(db, entries)
    assert result.count == 400 and len(stored(db)) == 400
    assert sync(db, entries[:200]).removed == 200 and len(stored(db)) == 200


# ---- one person's list is theirs -----------------------------------------------------------------------------------------------------


def test_one_persons_fetch_never_touches_anothers_list_or_ticks(db):
    sync(db, [entry(10), entry(20)])
    sync(db, [entry(10), entry(30)], steamid=OTHER)
    crud.set_wishlist_ticks(db, OTHER, [10], False)

    sync(db, [entry(10)])  # me again, dropping 20

    assert set(stored(db, OTHER)) == {10, 30} and stored(db, OTHER)[10].included_in_pick is False
    assert stored(db)[10].included_in_pick is True


def test_ticks_only_reach_the_persons_own_rows(db):
    sync(db, [entry(10)])
    sync(db, [entry(10)], steamid=OTHER)

    assert crud.set_wishlist_ticks(db, ME, [10, 99], False) == 1  # 99 is nobody's
    assert crud.set_wishlist_ticks(db, ME, [], False) == 0

    assert stored(db)[10].included_in_pick is False and stored(db, OTHER)[10].included_in_pick is True


def test_the_pick_pool_is_the_ticked_games_only(db):
    sync(db, [entry(10), entry(20), entry(30)])
    crud.set_wishlist_ticks(db, ME, [20], False)

    assert sorted(game.appid for game in crud.get_wishlist_pick_pool(db, ME)) == [10, 30]
    assert crud.get_wishlist_pick_pool(db, OTHER) == []


def test_removing_a_game_is_only_for_the_person_who_has_it(db):
    sync(db, [entry(10)])
    sync(db, [entry(10)], steamid=OTHER)

    assert crud.remove_from_wishlist(db, ME, 10) is True
    assert crud.remove_from_wishlist(db, ME, 10) is False
    assert crud.is_on_wishlist(db, ME, 10) is False and crud.is_on_wishlist(db, OTHER, 10) is True


# ---- hiding never costs a game its place on the wishlist (docs/ARCHITECTURE.md, section 8) ---------------------------------------------


def test_hiding_and_unhiding_a_library_game_leaves_the_wishlist_alone(db):
    crud.upsert_owned_games(db, ME, [SteamGame(appid=10, name="Game 10")])
    sync(db, [entry(10), entry(20)])
    crud.set_wishlist_ticks(db, ME, [10], False)
    before = {a: (r.priority, r.date_added, r.included_in_pick) for a, r in stored(db).items()}

    crud.set_hidden(db, ME, [10], True)
    assert {a: (r.priority, r.date_added, r.included_in_pick) for a, r in stored(db).items()} == before
    assert crud.is_on_wishlist(db, ME, 10)

    crud.set_hidden(db, ME, [10], False)
    assert {a: (r.priority, r.date_added, r.included_in_pick) for a, r in stored(db).items()} == before


def test_a_library_sync_that_hides_a_game_leaves_the_wishlist_alone(db):
    crud.upsert_owned_games(db, ME, [SteamGame(appid=10, name="Game 10"), SteamGame(appid=11, name="Game 11")])
    sync(db, [entry(10)])

    result = crud.sync_library(db, ME, [SteamGame(appid=11, name="Game 11")], max_share=0.5, free_allowance=10)  # 10 is gone from the library

    assert result.hidden == 1 and db.get(UserGame, (ME, 10)).hidden is True  # type: ignore[union-attr]
    assert crud.is_on_wishlist(db, ME, 10)


def test_a_wishlist_fetch_never_changes_the_library(db):
    crud.upsert_owned_games(db, ME, [SteamGame(appid=10, name="Game 10")])
    crud.set_hidden(db, ME, [10], True)

    sync(db, [entry(10), entry(20)])
    sync(db, [], [])

    row = db.get(UserGame, (ME, 10))
    assert row is not None and row.hidden is True and crud.count_visible(db, ME) == 0


def test_a_hidden_game_is_still_owned(db):
    crud.upsert_owned_games(db, ME, [SteamGame(appid=10, name="Game 10")])
    crud.set_hidden(db, ME, [10], True)

    assert crud.owns_game(db, ME, 10) is True and crud.owns_game(db, ME, 20) is False and crud.owns_game(db, OTHER, 10) is False


# ---- the cooldown ----------------------------------------------------------------------------------------------------------------------


def test_storing_a_wishlist_stamps_it_as_fetched_and_leaves_the_librarys_clock_alone(db):
    now = datetime.datetime(2026, 11, 19, 12, 0, 0)
    crud.claim_sync(db, ME, 600, now=now)  # the one cooldown, taken by "Fetch my games" before anything is asked of Steam
    assert crud.get_wishlist_fetched_at(db, ME) is None  # a claim says nothing about the wishlist: it may still fail

    crud.sync_wishlist(db, ME, [], [], cap=1000)

    assert crud.get_wishlist_fetched_at(db, ME) is not None  # "fetched, and empty", not "never fetched"
    assert db.get(User, ME).last_synced_at == now  # type: ignore[union-attr]


def test_a_second_fetch_moves_the_stamp_forward(db):
    crud.sync_wishlist(db, ME, [], [], cap=1000)
    first = crud.get_wishlist_fetched_at(db, ME)

    crud.sync_wishlist(db, ME, [], [], cap=1000)

    assert first is not None and crud.get_wishlist_fetched_at(db, ME) >= first  # type: ignore[operator]


def test_a_sync_for_somebody_else_does_not_mark_this_person_as_fetched(db):
    crud.sync_wishlist(db, OTHER, [], [], cap=1000)

    assert crud.get_wishlist_fetched_at(db, ME) is None


def test_never_fetched_is_none_for_everybody_who_has_not_fetched(db):
    assert crud.get_wishlist_fetched_at(db, ME) is None and crud.get_wishlist_fetched_at(db, "nobody") is None


# ---- deleting an account ---------------------------------------------------------------------------------------------------------------


def test_deleting_an_account_removes_its_wishlist_and_nobody_elses(db):
    sync(db, [entry(10), entry(20)])
    sync(db, [entry(10)], steamid=OTHER)

    assert crud.delete_user(db, ME) is not None

    assert stored(db) == {} and set(stored(db, OTHER)) == {10}
    assert db.get(Game, 10) is not None  # the shared table stays


def test_a_fetch_stores_the_sale_and_a_later_fetch_without_one_clears_it(db):
    ends = day(5)
    sync(db, [entry(10)], [StoreItem(10, "Game 10", 749, 1499, 50, ends)])
    game = db.get(Game, 10)
    assert (game.price_usd_cents, game.price_original_usd_cents, game.price_discount_pct, game.price_discount_ends_at) == (749, 1499, 50, ends)

    sync(db, [entry(10)], [StoreItem(10, "Game 10", 1499)])  # the sale is over: Steam sends the plain price
    db.refresh(game)
    assert (game.price_usd_cents, game.price_original_usd_cents, game.price_discount_pct, game.price_discount_ends_at) == (1499, None, None, None)


def test_the_wishlist_listing_carries_the_stored_sale(db):
    sync(db, [entry(10)], [StoreItem(10, "Game 10", 749, 1499, 50, day(5))])

    (listed,) = crud.get_wishlist_games(db, ME)

    assert (listed.price_usd_cents, listed.price_original_usd_cents, listed.price_discount_pct, listed.price_discount_ends_at) == (749, 1499, 50, day(5))
