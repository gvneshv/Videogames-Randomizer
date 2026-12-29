"""The copy of a person's data (app/account/data_export.py) and the command that writes it (app/account/export.py)."""

import csv
import datetime
import io
import json
import os
import stat
import zipfile

import pytest
from sqlalchemy import select
from cryptography.fernet import Fernet

from app.account import data_export
from app.account import export as export_account
from app.config import settings
from app.db import crud
from app.db.models import Folder, FolderGame, Game, User, UserAchievement, UserAchievementStep, UserGame, UserSession, WishlistGame
from app.steam.client import Game as SteamGame
from app.steam.client import StoreItem, WishlistEntry
from tests.helpers import OTHER, STEAMID

NOW = datetime.datetime(2026, 10, 28, 12, 0, 5, tzinfo=datetime.timezone.utc)


def _open(payload: bytes) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(payload))


# ---- collect ---------------------------------------------------------------------------------------------------------------------------


def test_collect_returns_the_accounts_own_data(world):
    factory, ids = world
    with factory() as db:
        data = data_export.collect(db, STEAMID, now=NOW)

    assert data is not None
    assert data["export"] == {"format_version": 1, "service": settings.site_name, "generated_at": "2026-10-28T12:00:05Z"}
    assert data["account"]["steam_id"] == STEAMID
    assert data["account"]["steam_display_name"] == "Tester"
    assert data["account"]["account_id"] == ids[STEAMID]  # readable, not the stored token
    assert data["account"]["account_created_at"].endswith("Z")
    assert data["account"]["library_last_fetched_at"] is None
    assert [g["name"] for g in data["games"]] == ["=HYPERLINK(\"http://evil\")", "Half-Life", "Ведьмак"]
    by_name = {g["name"]: g for g in data["games"]}
    assert by_name["Ведьмак"]["in_random_pool"] is False and by_name["Half-Life"]["in_random_pool"] is True
    assert by_name["Half-Life"]["hidden"] is False
    assert by_name["Half-Life"]["completed"] is False and by_name["Half-Life"]["added_at"].endswith("Z")
    assert data["files"] == {"wallpaper": True}


def test_the_copy_holds_every_reached_step_of_an_achievement_and_the_kept_promise_mark(world):
    factory, _ = world
    stamp = datetime.datetime(2026, 10, 1, 9, 30, 0)
    later = datetime.datetime(2026, 10, 20, 8, 0, 0)
    with factory() as db:
        db.add(UserAchievement(steamid=STEAMID, key="kept", tier=2, earned_at=later))
        db.add_all([UserAchievementStep(steamid=STEAMID, key="kept", tier=1, earned_at=stamp), UserAchievementStep(steamid=STEAMID, key="kept", tier=2, earned_at=later)])
        db.query(UserGame).filter(UserGame.steamid == STEAMID, UserGame.appid == db.scalars(select(Game.appid).where(Game.name == "Half-Life")).one()).update({"kept_at": stamp})
        db.commit()
        data = data_export.collect(db, STEAMID, now=NOW)

    assert data is not None
    assert data["achievements"][0]["steps"] == [{"step": 1, "reached_at": "2026-10-01T09:30:00Z"}, {"step": 2, "reached_at": "2026-10-20T08:00:00Z"}]
    assert {g["name"]: g["promise_kept_at"] for g in data["games"]}["Half-Life"] == "2026-10-01T09:30:00Z"


def test_nothing_of_anybody_else_is_in_the_copy(world):
    factory, ids = world
    with factory() as db:
        data = data_export.collect(db, STEAMID, now=NOW)
    text = json.dumps(data, ensure_ascii=False)
    assert OTHER not in text and ids[OTHER] not in text and "Somebody Else" not in text and "Other's Game" not in text


def test_games_are_listed_by_name_ignoring_case(world):
    """A plain sort puts every capital letter before every small one, which reads as a bug in a spreadsheet."""
    factory, _ = world
    with factory() as db:
        crud.get_or_create_user(db, "4")
        crud.upsert_owned_games(db, "4", [SteamGame(appid=1, name="Banana"), SteamGame(appid=2, name="apple"), SteamGame(appid=3, name="Cherry")])
        data = data_export.collect(db, "4", now=NOW)
    assert data is not None
    assert [game["name"] for game in data["games"]] == ["apple", "Banana", "Cherry"]


def test_an_unknown_account_has_no_copy(world):
    factory, _ = world
    with factory() as db:
        assert data_export.collect(db, "nobody") is None


def test_a_user_without_games_an_id_or_wallpaper_still_gets_a_valid_copy(world):
    factory, _ = world
    with factory() as db:
        crud.get_or_create_user(db, "3")
        data = data_export.collect(db, "3", now=NOW)
    assert data is not None
    assert data["games"] == [] and data["account"]["account_id"] is None and data["files"] == {"wallpaper": False}


def test_an_unreadable_stored_id_is_an_error_not_a_blank(world, monkeypatch):
    from cryptography.fernet import InvalidToken

    factory, _ = world
    monkeypatch.setattr(settings, "user_id_encryption_key", Fernet.generate_key().decode())
    with factory() as db, pytest.raises(InvalidToken):
        data_export.collect(db, STEAMID)


def test_every_column_that_is_stored_is_in_the_copy(world):
    """The guard: a new column must be exported (or this test and the privacy policy must be updated on purpose)."""
    assert set(data_export.USER_FIELDS) == {c.name for c in User.__table__.columns}
    assert set(data_export.GAME_FIELDS) | {"steamid"} == {c.name for c in UserGame.__table__.columns}
    # `id` is left out on purpose (it is the secret half of a login) and `steamid` is the account itself.
    assert set(data_export.SESSION_FIELDS) | {"id", "steamid"} == {c.name for c in UserSession.__table__.columns}
    # appid and name are in the copy for each game; the price columns are the store's, shared by everyone, and are not about the person.
    assert {c.name for c in Game.__table__.columns} == {"appid", "name", "price_usd_cents", "price_fetched_at", "price_original_usd_cents", "price_discount_pct", "price_discount_ends_at"}
    assert set(data_export.WISHLIST_FIELDS) | {"steamid"} == {c.name for c in WishlistGame.__table__.columns}
    # `id` and `folder_id` only mean something inside our database; `steamid` is the account itself.
    assert set(data_export.FOLDER_FIELDS) | {"id", "steamid"} == {c.name for c in Folder.__table__.columns}
    assert set(data_export.FOLDER_GAME_FIELDS) | {"folder_id", "steamid"} == {c.name for c in FolderGame.__table__.columns}
    assert set(data_export.ACHIEVEMENT_FIELDS) | {"steamid"} == {c.name for c in UserAchievement.__table__.columns}
    assert set(data_export.ACHIEVEMENT_STEP_FIELDS) | {"steamid", "key"} == {c.name for c in UserAchievementStep.__table__.columns}
    factory, _ = world
    with factory() as db:
        data = data_export.collect(db, STEAMID, now=NOW)
    assert data is not None
    assert set(data["account"]) == set(data_export.USER_FIELDS.values())
    assert set(data["games"][0]) == set(data_export.GAME_FIELDS.values()) | {"name"}
    assert set(data["sign_ins"][0]) == set(data_export.SESSION_FIELDS.values())
    assert data["wishlist"] == []  # nothing fetched yet, and the section is there anyway


def test_the_copy_holds_the_folders_with_their_games_including_hidden_ones_and_nobody_elses(world):
    factory, _ = world
    with factory() as db:
        mine = crud.create_folder(db, STEAMID, "Co-op", max_folders=20).id
        empty = crud.create_folder(db, STEAMID, "Empty", max_folders=20).id
        theirs = crud.create_folder(db, OTHER, "Not mine", max_folders=20).id
        crud.set_folder_members(db, STEAMID, mine, [10, 20], True)
        crud.set_folder_members(db, OTHER, theirs, [10], True)
        crud.set_hidden(db, STEAMID, [20], True)  # a hidden game keeps its folder, and the copy shows it
        data = data_export.collect(db, STEAMID, now=NOW)
    assert data is not None

    assert [folder["name"] for folder in data["folders"]] == ["Co-op", "Empty"]
    assert [game["steam_app_id"] for game in data["folders"][0]["games"]] == [10, 20]
    assert data["folders"][1]["games"] == []
    assert set(data["folders"][0]) == set(data_export.FOLDER_FIELDS.values()) | {"games"}
    assert set(data["folders"][0]["games"][0]) == set(data_export.FOLDER_GAME_FIELDS.values())
    assert "Not mine" not in json.dumps(data)
    assert empty  # (made above, only its id is unused)


def test_the_copy_holds_the_wishlist_with_the_ticks_and_nobody_elses(world):
    factory, _ = world
    when = datetime.datetime(2026, 3, 4, 5, 6, 7)
    with factory() as db:
        crud.sync_wishlist(db, STEAMID, [WishlistEntry(500, 2, when), WishlistEntry(501, 0, None)], [StoreItem(500, "Wanted", 1999), StoreItem(501, "Also wanted", None)], cap=1000)
        crud.sync_wishlist(db, OTHER, [WishlistEntry(502, 0, when)], [StoreItem(502, "Not mine", 1)], cap=1000)
        crud.set_wishlist_ticks(db, STEAMID, [501], False)
        db.get(User, STEAMID).wishlist_fetched_at = when  # type: ignore[union-attr]
        db.commit()
        data = data_export.collect(db, STEAMID, now=NOW)

    assert data is not None
    assert data["account"]["wishlist_last_fetched_at"] == "2026-03-04T05:06:07Z"
    assert data["wishlist"] == [
        {"steam_app_id": 501, "name": "Also wanted", "priority": 0, "added_to_steam_wishlist_at": None, "ticked_for_next_purchase": False},
        {"steam_app_id": 500, "name": "Wanted", "priority": 2, "added_to_steam_wishlist_at": "2026-03-04T05:06:07Z", "ticked_for_next_purchase": True},
    ]
    assert set(data["wishlist"][0]) == set(data_export.WISHLIST_FIELDS.values()) | {"name"}
    assert "Not mine" not in json.dumps(data, ensure_ascii=False)


def test_the_readme_describes_the_wishlist_section(world):
    factory, _ = world
    with factory() as db:
        data = data_export.collect(db, STEAMID, now=NOW)
    assert data is not None
    readme = data_export.readme_text(data)

    assert "wishlist (one entry per game on your Steam wishlist" in readme and "wishlist_last_fetched_at" in readme
    block = readme.split("wishlist (one entry")[1].split("sign_ins")[0]
    for field in data_export.WISHLIST_FIELDS.values():
        assert field in block, f"the README does not describe the wishlist field {field}"


def test_the_readme_describes_the_folders_section(world):
    factory, _ = world
    with factory() as db:
        data = data_export.collect(db, STEAMID, now=NOW)
    assert data is not None

    readme = data_export.readme_text(data)

    assert "folders (one entry per folder you made" in readme
    assert "steam_app_id" in readme.split("folders (one entry")[1].split("sign_ins")[0]


def test_the_copy_lists_the_accounts_own_sign_ins_without_their_ids(world):
    factory, _ = world
    with factory() as db:
        data = data_export.collect(db, STEAMID, now=NOW)
        own_id = db.query(UserSession.id).filter(UserSession.steamid == STEAMID).scalar()
    assert data is not None

    assert data["sign_ins"] == [{"signed_in_at": "2026-10-01T08:30:00Z", "last_used_at": "2026-10-01T08:30:00Z", "browser": "Firefox on Linux"}]
    assert own_id not in json.dumps(data)  # a copy of the data must not hold a working credential
    assert "Safari on iOS" not in json.dumps(data)  # someone else's device


# ---- the ZIP ---------------------------------------------------------------------------------------------------------------------------


def _zip_for(world, wallpaper=True):
    factory, _ = world
    with factory() as db:
        data = data_export.collect(db, STEAMID, now=NOW)
    assert data is not None
    return data, _open(data_export.build_zip(data, b"\xff\xd8jpeg" if wallpaper else None))


def test_the_zip_has_the_documented_files(world):
    _, archive = _zip_for(world)
    assert sorted(archive.namelist()) == ["README.txt", "account.json", "games.csv", "wallpaper.jpg"]
    assert archive.read("wallpaper.jpg") == b"\xff\xd8jpeg"
    assert archive.testzip() is None


def test_the_wallpaper_is_left_out_when_there_is_none(world):
    _, archive = _zip_for(world, wallpaper=False)
    assert "wallpaper.jpg" not in archive.namelist()


def test_the_json_is_the_collected_data_exactly(world):
    data, archive = _zip_for(world)
    assert json.loads(archive.read("account.json").decode("utf-8")) == data
    assert "Ведьмак" in archive.read("account.json").decode("utf-8")  # not escaped to В...: readable by a person too


def test_the_csv_opens_in_excel_with_non_latin_names(world):
    _, archive = _zip_for(world)
    raw = archive.read("games.csv")
    assert raw.startswith(b"\xef\xbb\xbf")  # the byte-order mark Excel needs to read UTF-8
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
    assert rows[0] == ["steam_app_id", "name", "in_random_pool", "completed", "hidden", "locked_in_at", "added_at"]
    names = {row[1] for row in rows[1:]}
    assert "Ведьмак" in names and "Half-Life" in names
    assert all(row[2] in ("true", "false") and row[3] in ("true", "false") for row in rows[1:])
    assert b"\r\n" in raw


@pytest.mark.parametrize("name", ["=1+1", "+1", "-1", "@SUM(A1)", "\t=1", "=HYPERLINK(\"http://evil\")"])
def test_a_name_that_a_spreadsheet_would_run_as_a_formula_is_defused_in_the_csv_only(name):
    game = {"steam_app_id": 1, "name": name, "in_random_pool": True, "completed": False, "hidden": False, "locked_in_at": None, "added_at": None}
    cell = list(csv.reader(io.StringIO(data_export.games_csv([game]).decode("utf-8-sig"))))[1][1]
    assert cell == "'" + name


def test_ordinary_names_are_not_touched_in_the_csv():
    game = {"steam_app_id": 1, "name": "Half-Life 2: Episode One", "in_random_pool": True, "completed": False, "hidden": False, "locked_in_at": None, "added_at": None}
    assert list(csv.reader(io.StringIO(data_export.games_csv([game]).decode("utf-8-sig"))))[1][1] == "Half-Life 2: Episode One"


def test_a_name_with_commas_and_quotes_survives_the_csv():
    name = 'He said, "Run!"'
    game = {"steam_app_id": 1, "name": name, "in_random_pool": True, "completed": True, "hidden": False, "locked_in_at": None, "added_at": "2026-01-01T00:00:00Z"}
    row = list(csv.reader(io.StringIO(data_export.games_csv([game]).decode("utf-8-sig"))))[1]
    assert row == ["1", name, "true", "true", "false", "", "2026-01-01T00:00:00Z"]


def test_the_readme_explains_every_field_and_what_is_missing(world):
    data, archive = _zip_for(world)
    readme = archive.read("README.txt").decode("utf-8")
    for field in [*data["account"], *data["games"][0], *data["sign_ins"][0], "sign_ins"]:
        assert field in readme, f"README.txt does not explain {field}"
    for phrase in ("NOT INCLUDED", "Server logs", "Backups", "privacy@example.test", "private account ID"):
        assert phrase in readme


# ---- the command -----------------------------------------------------------------------------------------------------------------------


def test_the_command_writes_the_zip_and_reports_it(world, tmp_path, capsys):
    _, ids = world
    out = tmp_path / "copy.zip"

    code = export_account.main(["--account-id", ids[STEAMID], "--out", str(out)])

    assert code == 0
    archive = zipfile.ZipFile(out)
    assert json.loads(archive.read("account.json"))["account"]["steam_id"] == STEAMID
    assert "wallpaper.jpg" in archive.namelist()  # taken from the media folder
    printed = capsys.readouterr().out
    assert str(out) in printed and "3 games" in printed and ids[STEAMID] not in printed and STEAMID not in printed


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_the_file_is_readable_by_its_owner_only(world, tmp_path):
    _, ids = world
    out = tmp_path / "copy.zip"
    export_account.main(["--account-id", ids[STEAMID], "--out", str(out)])
    assert stat.S_IMODE(out.stat().st_mode) == 0o600


def test_an_existing_file_is_never_overwritten(world, tmp_path, capsys):
    _, ids = world
    out = tmp_path / "copy.zip"
    out.write_bytes(b"precious")

    assert export_account.main(["--account-id", ids[STEAMID], "--out", str(out)]) == 2

    assert out.read_bytes() == b"precious"
    assert "Nothing was exported" in capsys.readouterr().err


def test_an_id_typed_in_lower_case_with_spaces_works(world, tmp_path):
    _, ids = world
    out = tmp_path / "copy.zip"
    assert export_account.main(["--account-id", *ids[STEAMID].lower().split("-"), "--out", str(out)]) == 0
    assert out.exists()


def test_a_steamid_is_not_enough(world, tmp_path, capsys):
    out = tmp_path / "copy.zip"
    assert export_account.main(["--account-id", STEAMID, "--out", str(out)]) == 1
    assert not out.exists() and "No account has that ID" in capsys.readouterr().err


def test_the_wrong_key_stops_with_a_clear_message_and_writes_nothing(world, tmp_path, monkeypatch, capsys):
    _, ids = world
    monkeypatch.setattr(settings, "user_id_encryption_key", Fernet.generate_key().decode())
    out = tmp_path / "copy.zip"

    assert export_account.main(["--account-id", ids[STEAMID], "--out", str(out)]) == 1

    assert "USER_ID_ENCRYPTION_KEY" in capsys.readouterr().err and not out.exists()


def test_the_default_copy_is_named_after_the_steamid_in_the_export_folder(world, tmp_path, monkeypatch, capsys):
    _, ids = world
    monkeypatch.setattr(settings, "export_dir", str(tmp_path / "exports"))

    assert export_account.main(["--account-id", ids[STEAMID]]) == 0

    created = tmp_path / "exports" / f"{STEAMID}.zip"
    assert json.loads(zipfile.ZipFile(created).read("account.json"))["account"]["steam_id"] == STEAMID
    assert ids[STEAMID] not in capsys.readouterr().out  # the ID is never echoed


def test_a_newer_default_copy_replaces_the_older_one_and_leaves_no_temporary_file(world, tmp_path, monkeypatch):
    _, ids = world
    folder = tmp_path / "exports"
    monkeypatch.setattr(settings, "export_dir", str(folder))
    folder.mkdir()
    (folder / f"{STEAMID}.zip").write_bytes(b"stale")
    (folder / f".{STEAMID}.zip.tmp").write_bytes(b"crashed earlier")

    assert export_account.main(["--account-id", ids[STEAMID]]) == 0

    assert zipfile.is_zipfile(folder / f"{STEAMID}.zip")
    assert [p.name for p in folder.iterdir()] == [f"{STEAMID}.zip"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_the_export_folder_and_its_files_are_private(world, tmp_path, monkeypatch):
    _, ids = world
    folder = tmp_path / "exports"
    monkeypatch.setattr(settings, "export_dir", str(folder))
    export_account.main(["--account-id", ids[STEAMID]])
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert stat.S_IMODE((folder / f"{STEAMID}.zip").stat().st_mode) == 0o600


def test_without_an_id_the_command_asks_for_it_and_for_an_address(world, tmp_path, monkeypatch, capsys):
    _, ids = world
    monkeypatch.setattr(settings, "export_dir", str(tmp_path / "exports"))
    answers = iter([ids[STEAMID].lower().replace("-", " "), ""])  # a sloppily pasted ID, then no e-mail address
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    assert export_account.main([]) == 0

    assert (tmp_path / "exports" / f"{STEAMID}.zip").exists()


def test_with_an_id_on_the_command_line_nothing_is_asked(world, tmp_path, monkeypatch):
    _, ids = world
    monkeypatch.setattr(settings, "export_dir", str(tmp_path / "exports"))

    def refuse(prompt=""):
        raise AssertionError("a scripted run must not wait for input")

    monkeypatch.setattr("builtins.input", refuse)
    assert export_account.main(["--account-id", ids[STEAMID]]) == 0


def test_no_id_and_nobody_to_ask_stops_cleanly(world, monkeypatch, capsys):
    def eof(prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", eof)
    assert export_account.main([]) == 1
    assert "No account ID given" in capsys.readouterr().err


def test_a_mailed_copy_and_a_chosen_path_cannot_be_combined(world, tmp_path):
    _, ids = world
    with pytest.raises(SystemExit):
        export_account.main(["--account-id", ids[STEAMID], "--email", "a@b.co", "--out", str(tmp_path / "x.zip")])


def test_exporting_changes_nothing(world, tmp_path):
    factory, ids = world
    with factory() as db:
        before = data_export.collect(db, STEAMID, now=NOW)
    export_account.main(["--account-id", ids[STEAMID], "--out", str(tmp_path / "copy.zip")])
    with factory() as db:
        assert data_export.collect(db, STEAMID, now=NOW) == before
