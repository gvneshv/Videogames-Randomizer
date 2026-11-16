"""`python -m app.wallpaper.delete` and `python -m app.account.show`, plus the prompt both share with the other commands (app/account/cli_support.py)."""

import pytest

from app.account import cli_support
from app.wallpaper import delete as delete_wallpaper
from app.account import show as show_account
from app.config import settings
from app.db import crud
from app.wallpaper.storage import wallpaper_path
from tests.ops.test_data_export import OTHER, STEAMID
from tests.ops.test_data_export import world as _world  # noqa: F401  (re-registered below)


@pytest.fixture
def world(_world, monkeypatch):
    """The shared two-user world, with these commands' database sessions pointed at it as well."""
    factory, ids = _world
    monkeypatch.setattr(delete_wallpaper, "SessionLocal", factory)
    monkeypatch.setattr(show_account, "SessionLocal", factory)
    return factory, ids

# ---- the prompt ---------------------------------------------------------------------------------------------------------------------------


def test_words_given_on_the_command_line_are_joined():
    assert cli_support.get_account_id(["k7m2p", "xq4rt"], nothing_done="x") == "k7m2p xq4rt"


def test_a_missing_id_is_asked_for(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt="": "  ABCDE-FGHJK  ")
    assert cli_support.get_account_id(None, nothing_done="x") == "ABCDE-FGHJK"


def test_an_empty_answer_is_not_an_id(monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda prompt="": "   ")
    assert cli_support.get_account_id(None, nothing_done="Nothing was shown.") is None
    assert "No account ID given. Nothing was shown." in capsys.readouterr().err


# ---- delete_wallpaper ---------------------------------------------------------------------------------------------------------------------


def test_only_the_wallpaper_goes(world, capsys):
    factory, ids = world
    path = wallpaper_path(STEAMID)
    assert path.exists()

    assert delete_wallpaper.main(["--account-id", ids[STEAMID], "--yes"]) == 0

    assert not path.exists()
    with factory() as db:  # the account and its library are still there
        assert crud.find_steamid_by_account_id(db, ids[STEAMID]) == STEAMID
        assert len(crud.get_user_games(db, STEAMID)) == 3
    assert "untouched" in capsys.readouterr().out


def test_somebody_elses_wallpaper_is_not_touched(world):
    _, ids = world
    other = wallpaper_path(OTHER)
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_bytes(b"\xff\xd8other")

    delete_wallpaper.main(["--account-id", ids[STEAMID], "--yes"])

    assert other.exists()


def test_no_wallpaper_is_not_an_error(world, capsys):
    _, ids = world
    wallpaper_path(STEAMID).unlink()
    assert delete_wallpaper.main(["--account-id", ids[STEAMID], "--yes"]) == 0
    assert "no wallpaper" in capsys.readouterr().out


def test_declining_keeps_the_wallpaper(world, monkeypatch):
    _, ids = world
    monkeypatch.setattr("builtins.input", lambda prompt="": "no")
    assert delete_wallpaper.main(["--account-id", ids[STEAMID]]) == 1
    assert wallpaper_path(STEAMID).exists()


def test_an_unknown_id_deletes_nothing(world, capsys):
    assert delete_wallpaper.main(["--account-id", "AAAAA-AAAAA-AAAAA-AAAAA", "--yes"]) == 1
    assert wallpaper_path(STEAMID).exists() and "No account has that ID" in capsys.readouterr().err


def test_a_steamid_is_not_enough_to_delete_a_wallpaper(world):
    assert delete_wallpaper.main(["--account-id", STEAMID, "--yes"]) == 1
    assert wallpaper_path(STEAMID).exists()


def test_a_file_error_is_reported_with_exit_code_2(world, monkeypatch, capsys):
    _, ids = world
    path = wallpaper_path(STEAMID)

    def fail(self, *args, **kwargs):
        raise PermissionError("locked")

    monkeypatch.setattr(type(path), "unlink", fail)
    assert delete_wallpaper.main(["--account-id", ids[STEAMID], "--yes"]) == 2
    assert "run the same command again" in capsys.readouterr().err.lower()


# ---- show_account -------------------------------------------------------------------------------------------------------------------------


def test_the_account_and_the_whole_library_are_shown(world, capsys):
    _, ids = world
    assert show_account.main(["--account-id", ids[STEAMID]]) == 0
    out = capsys.readouterr().out
    assert STEAMID in out and "Tester" in out and "Games in the library:  3" in out
    assert "Half-Life" in out and "Ведьмак" in out


def test_the_choices_and_the_id_are_not_shown(world, capsys):
    _, ids = world
    show_account.main(["--account-id", ids[STEAMID]])
    out = capsys.readouterr().out
    assert ids[STEAMID] not in out
    for hidden in ("in_random_pool", "completed", "wallpaper", "true", "false"):
        assert hidden not in out.lower()


def test_nothing_of_another_account_is_shown(world, capsys):
    _, ids = world
    show_account.main(["--account-id", ids[STEAMID]])
    out = capsys.readouterr().out
    assert OTHER not in out and "Somebody Else" not in out and "Other's Game" not in out


def test_no_games_shows_only_the_details(world, capsys):
    _, ids = world
    show_account.main(["--account-id", ids[STEAMID], "--no-games"])
    out = capsys.readouterr().out
    assert "Games in the library:  3" in out and "Half-Life" not in out


def test_an_unknown_id_shows_nothing(world, capsys):
    assert show_account.main(["--account-id", STEAMID]) == 1
    captured = capsys.readouterr()
    assert STEAMID not in captured.out and "No account has that ID" in captured.err


def test_showing_changes_nothing(world):
    factory, ids = world
    with factory() as db:
        before = crud.get_user_library(db, STEAMID)
    show_account.main(["--account-id", ids[STEAMID]])
    with factory() as db:
        after = crud.get_user_library(db, STEAMID)
    assert [(g.appid, flag) for g, flag in before] == [(g.appid, flag) for g, flag in after]
