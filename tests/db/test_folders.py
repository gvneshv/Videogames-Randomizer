"""Custom folders at the database level: names, the cap, membership, and the rule that hiding a game never costs it its folders.

The rules (docs/ARCHITECTURE.md, section 8): a hidden game keeps its list memberships, the folder views skip it while it is hidden and show it again when it is back.
"""

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import crud
from app.db.models import Folder, FolderGame, UserGame
from app.db.session import Base
from app.steam.client import Game as SteamGame

ME = "steam1"
OTHER = "steam2"
CAP = 20


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    for steamid in (ME, OTHER):
        crud.get_or_create_user(session, steamid)
        crud.upsert_owned_games(session, steamid, [SteamGame(appid=n, name=f"Game {n}") for n in (10, 20, 30)])
    try:
        yield session
    finally:
        session.close()


def make(db, name="Co-op", steamid=ME) -> int:
    return crud.create_folder(db, steamid, name, max_folders=CAP).id


def names(games) -> list[str]:
    return [game.name for game in games]


# ---- names ---------------------------------------------------------------------------------------------------------------------------


def test_a_name_is_tidied_before_it_is_stored(db):
    folder = crud.create_folder(db, ME, "  Short \t  games\n ", max_folders=CAP)

    assert folder.name == "Short games"


@pytest.mark.parametrize(
    ("name", "code"),
    [("", "name_empty"), (" \t\n", "name_empty"), ("x" * (crud.FOLDER_NAME_MAX + 1), "name_too_long"), ("bad\x00name", "name_invalid"), ("bell\x07", "name_invalid")],
)
def test_an_unusable_name_is_refused_with_its_reason(db, name, code):
    with pytest.raises(crud.FolderError) as caught:
        crud.create_folder(db, ME, name, max_folders=CAP)

    assert caught.value.code == code
    assert db.scalar(select(func.count()).select_from(Folder)) == 0


def test_the_longest_allowed_name_is_accepted_and_one_more_character_is_not(db):
    crud.create_folder(db, ME, "x" * crud.FOLDER_NAME_MAX, max_folders=CAP)

    with pytest.raises(crud.FolderError):
        crud.create_folder(db, ME, "y" * (crud.FOLDER_NAME_MAX + 1), max_folders=CAP)


def test_a_name_that_differs_only_by_capitals_or_spaces_is_taken(db):
    make(db, "Co-op")

    for clash in ("co-OP", "  Co-op  "):
        with pytest.raises(crud.FolderError) as caught:
            crud.create_folder(db, ME, clash, max_folders=CAP)
        assert caught.value.code == "name_taken"


def test_two_people_can_use_the_same_folder_name(db):
    make(db, "Co-op", ME)

    assert make(db, "Co-op", OTHER)


def test_the_cap_is_enforced_per_person(db):
    for n in range(3):
        crud.create_folder(db, ME, f"Folder {n}", max_folders=3)

    with pytest.raises(crud.FolderError) as caught:
        crud.create_folder(db, ME, "One too many", max_folders=3)
    assert caught.value.code == "limit_reached"
    assert make(db, "Somebody else's first", OTHER)  # the cap is not shared


def test_the_cap_allows_exactly_that_many(db):
    crud.create_folder(db, ME, "First", max_folders=1)

    with pytest.raises(crud.FolderError):
        crud.create_folder(db, ME, "Second", max_folders=1)
    assert len(crud.get_folders(db, ME)) == 1


def test_an_integrity_problem_that_is_not_a_taken_name_is_not_reported_as_one(db, monkeypatch):
    """E.g. a generated id that collides with an existing one (what a copy that did not move the id counter causes on PostgreSQL)."""
    from sqlalchemy.exc import IntegrityError

    def fail(*_args, **_kwargs):
        raise IntegrityError("INSERT", {}, Exception("duplicate key value violates unique constraint folders_pkey"))

    monkeypatch.setattr(db, "commit", fail)

    with pytest.raises(IntegrityError):
        crud.create_folder(db, ME, "Fresh name", max_folders=CAP)


def test_a_clash_that_only_the_constraint_can_see_is_reported_as_a_taken_name(db, monkeypatch):
    """Two presses at once: both pass the check, the second one hits the unique constraint."""
    from sqlalchemy.exc import IntegrityError

    make(db, "Co-op")
    real_in_use = crud._name_in_use
    calls = []

    def blind_the_first_check(*args, **kwargs):
        calls.append(1)
        return False if len(calls) == 1 else real_in_use(*args, **kwargs)  # the pre-check misses the clash; the re-check after the failure sees it

    real_commit = db.commit
    monkeypatch.setattr(crud, "_name_in_use", blind_the_first_check)
    monkeypatch.setattr(db, "commit", lambda: (_ for _ in ()).throw(IntegrityError("INSERT", {}, Exception("uq_folders_steamid_name"))) if len(calls) == 1 else real_commit())

    with pytest.raises(crud.FolderError) as caught:
        crud.create_folder(db, ME, "co-op", max_folders=CAP)

    assert caught.value.code == "name_taken"


def test_folders_are_listed_by_name_ignoring_capitals(db):
    for name in ("banana", "Cherry", "apple"):
        make(db, name)

    assert [folder.name for folder in crud.get_folders(db, ME)] == ["apple", "banana", "Cherry"]


# ---- rename and delete ---------------------------------------------------------------------------------------------------------------


def test_a_folder_can_be_renamed_including_only_its_capitals(db):
    folder_id = make(db, "co-op")

    assert crud.rename_folder(db, ME, folder_id, "Co-op").name == "Co-op"
    assert crud.rename_folder(db, ME, folder_id, "Local co-op").name == "Local co-op"


def test_a_rename_cannot_take_another_folders_name(db):
    make(db, "Co-op")
    other = make(db, "Short")

    with pytest.raises(crud.FolderError) as caught:
        crud.rename_folder(db, ME, other, "CO-OP")

    assert caught.value.code == "name_taken"
    assert crud.get_folders(db, ME)[1].name == "Short"


def test_someone_elses_folder_cannot_be_renamed_deleted_or_read(db):
    theirs = make(db, "Theirs", OTHER)

    with pytest.raises(crud.FolderError) as caught:
        crud.rename_folder(db, ME, theirs, "Mine now")
    assert caught.value.code == "not_found"
    assert crud.delete_folder(db, ME, theirs) is False
    assert crud.get_folder_games(db, ME, theirs) is None
    with pytest.raises(crud.FolderError):
        crud.set_folder_members(db, ME, theirs, [10], True)
    assert crud.get_folders(db, OTHER)[0].name == "Theirs"


def test_deleting_a_folder_removes_its_memberships_but_not_the_games(db):
    folder_id = make(db)
    other_folder = make(db, "Keep")
    crud.set_folder_members(db, ME, folder_id, [10, 20], True)
    crud.set_folder_members(db, ME, other_folder, [10], True)

    assert crud.delete_folder(db, ME, folder_id) is True

    assert db.scalar(select(func.count()).select_from(FolderGame).where(FolderGame.folder_id == folder_id)) == 0
    assert names(crud.get_folder_games(db, ME, other_folder) or []) == ["Game 10"]  # another folder's membership is untouched
    assert db.scalar(select(func.count()).select_from(UserGame).where(UserGame.steamid == ME)) == 3
    assert crud.delete_folder(db, ME, folder_id) is False  # already gone


# ---- membership ----------------------------------------------------------------------------------------------------------------------


def test_games_go_in_and_out_and_the_counts_say_how_many_changed(db):
    folder_id = make(db)

    assert crud.set_folder_members(db, ME, folder_id, [10, 20], True) == 2
    assert crud.set_folder_members(db, ME, folder_id, [20, 30], True) == 1  # 20 was already there
    assert names(crud.get_folder_games(db, ME, folder_id) or []) == ["Game 10", "Game 20", "Game 30"]
    assert crud.set_folder_members(db, ME, folder_id, [10, 99], False) == 1  # 99 was never in it
    assert names(crud.get_folder_games(db, ME, folder_id) or []) == ["Game 20", "Game 30"]


def test_a_game_the_person_does_not_own_is_ignored(db):
    crud.upsert_owned_games(db, OTHER, [SteamGame(appid=99, name="Only theirs")])
    folder_id = make(db)

    assert crud.set_folder_members(db, ME, folder_id, [99, 12345], True) == 0
    assert db.scalar(select(func.count()).select_from(FolderGame)) == 0


def test_a_game_can_be_in_several_folders(db):
    first, second = make(db, "A"), make(db, "B")
    crud.set_folder_members(db, ME, first, [10], True)
    crud.set_folder_members(db, ME, second, [10], True)

    assert [folder.game_count for folder in crud.get_folders(db, ME)] == [1, 1]


def test_a_game_names_the_folders_that_hold_it_and_nobody_elses(db):
    first, second = make(db, "A"), make(db, "B")
    theirs = make(db, "Theirs", OTHER)
    crud.set_folder_members(db, ME, first, [10, 20], True)
    crud.set_folder_members(db, ME, second, [20], True)
    crud.set_folder_members(db, OTHER, theirs, [10], True)

    assert crud.get_game_folder_ids(db, ME, 10) == [first]
    assert crud.get_game_folder_ids(db, ME, 20) == [first, second]
    assert crud.get_game_folder_ids(db, ME, 30) == []
    assert crud.get_game_folder_ids(db, ME, 999) == []


def test_folder_games_are_sorted_by_name_ignoring_capitals(db):
    crud.upsert_owned_games(db, ME, [SteamGame(appid=40, name="alpha"), SteamGame(appid=50, name="Beta")])
    folder_id = make(db)
    crud.set_folder_members(db, ME, folder_id, [50, 40, 10], True)

    assert names(crud.get_folder_games(db, ME, folder_id) or []) == ["alpha", "Beta", "Game 10"]


def test_folders_do_not_touch_the_random_pool_or_the_flags_of_a_game(db):
    folder_id = make(db)
    crud.set_folder_members(db, ME, folder_id, [10], True)

    row = db.get(UserGame, (ME, 10))
    assert row is not None and row.included_in_random and not row.completed and not row.hidden
    assert crud.count_included(db, ME) == 3


# ---- limiting the random pool to folders (the open ones, in the Folders panel) ------------------------------------------------------------


def test_the_games_can_be_limited_to_the_union_of_some_folders(db):
    a, b = make(db, "A"), make(db, "B")
    crud.set_folder_members(db, ME, a, [10, 20], True)
    crud.set_folder_members(db, ME, b, [20, 30], True)

    assert names(sorted(crud.get_user_games(db, ME, folder_ids=[a]), key=lambda g: g.appid)) == ["Game 10", "Game 20"]
    assert sorted(game.appid for game in crud.get_user_games(db, ME, folder_ids=[a, b])) == [10, 20, 30]  # a game in both folders is listed once
    assert crud.get_user_games(db, ME, folder_ids=[]) == []  # "no folders" is no games, while None is "no filter"
    assert len(crud.get_user_games(db, ME, folder_ids=None)) == 3


def test_a_folder_limit_keeps_the_pool_rules_and_hides_hidden_games(db):
    a = make(db, "A")
    crud.set_folder_members(db, ME, a, [10, 20, 30], True)
    crud.set_included(db, ME, [10], False)
    crud.set_completed(db, ME, [20], True)

    assert [game.appid for game in crud.get_user_games(db, ME, included_only=True, folder_ids=[a])] == [30]

    crud.set_hidden(db, ME, [30], True)
    assert crud.get_user_games(db, ME, included_only=True, folder_ids=[a]) == []


def test_a_folder_limit_refuses_an_id_that_is_not_the_users(db):
    mine, theirs = make(db, "Mine"), make(db, "Theirs", OTHER)

    for ids in ([theirs], [mine, theirs], [999_999]):
        with pytest.raises(crud.FolderError) as error:
            crud.get_user_games(db, ME, folder_ids=ids)
        assert error.value.code == "not_found"


# ---- hidden games keep their folders -------------------------------------------------------------------------------------------------


def test_a_hidden_game_keeps_its_folder_is_not_shown_in_it_and_returns_when_unhidden(db):
    folder_id = make(db)
    crud.set_folder_members(db, ME, folder_id, [10, 20], True)

    crud.set_hidden(db, ME, [10], True)

    assert names(crud.get_folder_games(db, ME, folder_id) or []) == ["Game 20"]
    assert crud.get_folders(db, ME)[0].game_count == 1  # the count agrees with what is shown
    assert db.get(FolderGame, (folder_id, 10)) is not None  # ... but the membership itself is still stored

    crud.set_hidden(db, ME, [10], False)

    assert names(crud.get_folder_games(db, ME, folder_id) or []) == ["Game 10", "Game 20"]
    assert crud.get_folders(db, ME)[0].game_count == 2


def test_a_sync_that_hides_a_game_leaves_its_folders_alone(db):
    folder_id = make(db)
    crud.set_folder_members(db, ME, folder_id, [10, 20, 30], True)

    # Steam no longer lists 30: the sync hides it (it never deletes), so the membership must survive.
    crud.sync_library(db, ME, [SteamGame(appid=10, name="Game 10"), SteamGame(appid=20, name="Game 20")], max_share=0.5, free_allowance=10)

    assert db.get(FolderGame, (folder_id, 30)) is not None
    assert names(crud.get_folder_games(db, ME, folder_id) or []) == ["Game 10", "Game 20"]


def test_a_game_can_be_put_in_a_folder_while_hidden_and_shows_up_when_it_returns(db):
    folder_id = make(db)
    crud.set_hidden(db, ME, [10], True)

    assert crud.set_folder_members(db, ME, folder_id, [10], True) == 1
    assert crud.get_folder_games(db, ME, folder_id) == []
    crud.set_hidden(db, ME, [10], False)
    assert names(crud.get_folder_games(db, ME, folder_id) or []) == ["Game 10"]


# ---- deleting the account ------------------------------------------------------------------------------------------------------------


def test_deleting_an_account_removes_its_folders_and_memberships_and_nobody_elses(db):
    mine, theirs = make(db, "Mine"), make(db, "Theirs", OTHER)
    crud.set_folder_members(db, ME, mine, [10, 20], True)
    crud.set_folder_members(db, OTHER, theirs, [10], True)

    crud.delete_user(db, ME)

    assert db.scalar(select(func.count()).select_from(Folder).where(Folder.steamid == ME)) == 0
    assert db.scalar(select(func.count()).select_from(FolderGame).where(FolderGame.steamid == ME)) == 0
    assert names(crud.get_folder_games(db, OTHER, theirs) or []) == ["Game 10"]