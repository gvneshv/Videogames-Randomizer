"""Deleting an account: crud.delete_user, the command (app/account/delete.py) and where wallpapers are stored (app/wallpaper/storage.py)."""

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.account import delete as delete_account
from app.config import settings
from app.db import crud
from app.db.models import Game, User, UserGame
from app.db.session import Base
from app.steam.client import Game as SteamGame
from app.wallpaper.storage import wallpaper_path

STEAMID = "76561198000000001"
OTHER = "76561198000000002"


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A database with two users (with games, IDs and wallpapers) that the command runs against; yields a function opening a fresh session."""
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(delete_account, "SessionLocal", factory)
    monkeypatch.setattr(settings, "media_dir", str(tmp_path / "media"))

    ids = {}
    with factory() as db:
        for steamid in (STEAMID, OTHER):
            crud.get_or_create_user(db, steamid)
            crud.ensure_account_id(db, steamid)
            crud.upsert_owned_games(db, steamid, [SteamGame(appid=10, name="A"), SteamGame(appid=20, name="B")])
            ids[steamid] = crud.get_account_id(db, steamid)
            path = wallpaper_path(steamid)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"jpeg")
    yield factory, ids
    engine.dispose()


def _exists(factory, steamid) -> bool:
    with factory() as db:
        return db.get(User, steamid) is not None


def _games(factory, steamid) -> int:
    with factory() as db:
        return len(db.scalars(select(UserGame).where(UserGame.steamid == steamid)).all())


def test_it_deletes_the_user_their_games_and_their_wallpaper(world, capsys):
    factory, ids = world

    code = delete_account.main(["--account-id", ids[STEAMID], "--yes"])

    assert code == 0
    assert not _exists(factory, STEAMID) and _games(factory, STEAMID) == 0
    assert not wallpaper_path(STEAMID).exists()
    assert STEAMID in capsys.readouterr().out


def test_nobody_else_is_touched(world):
    factory, ids = world
    delete_account.main(["--account-id", ids[STEAMID], "--yes"])
    assert _exists(factory, OTHER) and _games(factory, OTHER) == 2
    assert wallpaper_path(OTHER).read_bytes() == b"jpeg"


def test_an_id_pasted_with_spaces_and_lower_case_works(world):
    factory, ids = world
    typed = ids[STEAMID].lower().split("-")  # arrives from the shell as several words
    assert delete_account.main(["--account-id", *typed, "--yes"]) == 0
    assert not _exists(factory, STEAMID)


def test_the_steamid_does_not_identify_anyone(world, capsys):
    factory, _ids = world
    assert delete_account.main(["--account-id", STEAMID, "--yes"]) == 1
    assert _exists(factory, STEAMID) and wallpaper_path(STEAMID).exists()
    assert "No account has that ID" in capsys.readouterr().err


def test_an_unknown_id_deletes_nothing(world):
    factory, _ids = world
    assert delete_account.main(["--account-id", "AAAAA-AAAAA-AAAAA-AAAAA", "--yes"]) == 1
    assert _exists(factory, STEAMID) and _exists(factory, OTHER)


def test_it_asks_first_and_stops_on_anything_but_yes(world, monkeypatch):
    factory, ids = world
    monkeypatch.setattr("builtins.input", lambda _prompt: "y")  # "y" is not "yes": a slip of the finger must not erase someone
    assert delete_account.main(["--account-id", ids[STEAMID]]) == 1
    assert _exists(factory, STEAMID) and wallpaper_path(STEAMID).exists()


def test_it_goes_ahead_when_the_operator_types_yes(world, monkeypatch):
    factory, ids = world
    monkeypatch.setattr("builtins.input", lambda _prompt: " YES ")
    assert delete_account.main(["--account-id", ids[STEAMID]]) == 0
    assert not _exists(factory, STEAMID)


def test_a_user_who_never_generated_a_wallpaper_is_deleted_all_the_same(world):
    factory, ids = world
    wallpaper_path(STEAMID).unlink()
    assert delete_account.main(["--account-id", ids[STEAMID], "--yes"]) == 0
    assert not _exists(factory, STEAMID)


def test_the_wrong_key_stops_everything_with_a_clear_message(world, monkeypatch, capsys):
    factory, ids = world
    monkeypatch.setattr(settings, "user_id_encryption_key", Fernet.generate_key().decode())

    assert delete_account.main(["--account-id", ids[STEAMID], "--yes"]) == 1

    assert "USER_ID_ENCRYPTION_KEY" in capsys.readouterr().err
    assert _exists(factory, STEAMID) and wallpaper_path(STEAMID).exists()


def test_a_database_failure_is_reported_and_the_command_can_simply_be_run_again(world, monkeypatch, capsys):
    """The wallpaper is deleted first, so after a failed database step the user is still findable and a second run finishes the job."""
    factory, ids = world
    real = crud.delete_user

    def broken(db, steamid):
        raise RuntimeError("connection lost")

    monkeypatch.setattr(crud, "delete_user", broken)
    assert delete_account.main(["--account-id", ids[STEAMID], "--yes"]) == 2
    assert "run the same command again" in capsys.readouterr().err.lower()
    assert _exists(factory, STEAMID) and not wallpaper_path(STEAMID).exists()

    monkeypatch.setattr(crud, "delete_user", real)
    assert delete_account.main(["--account-id", ids[STEAMID], "--yes"]) == 0
    assert not _exists(factory, STEAMID)


def test_the_account_id_is_never_printed_back(world, capsys):
    _factory, ids = world
    delete_account.main(["--account-id", ids[STEAMID], "--yes"])
    out = capsys.readouterr()
    assert ids[STEAMID] not in out.out + out.err


# ---- wallpaper_path --------------------------------------------------------------------------------------------------------------------


def test_the_wallpaper_lives_under_the_media_folder_named_by_steamid(tmp_path):
    assert wallpaper_path("76561198000000001", tmp_path) == tmp_path / "wallpapers" / "76561198000000001.jpg"


@pytest.mark.parametrize("bad", ["", "../etc/passwd", "1/2", "12\\34", "1.5", " 123", "١٢٣", "123\n", "abc"])
def test_anything_but_digits_is_refused_so_it_can_never_become_a_path(tmp_path, bad):
    with pytest.raises(ValueError):
        wallpaper_path(bad, tmp_path)


# ---- crud.delete_user -----------------------------------------------------------------------------------------------------------------------


def _library(db, steamid, *appids):
    crud.get_or_create_user(db, steamid)
    crud.upsert_owned_games(db, steamid, [SteamGame(appid=a, name=f"Game {a}") for a in appids])


def test_deleting_a_user_removes_their_rows_and_only_theirs(db):
    _library(db, "1", 10, 20, 30)
    _library(db, "2", 20, 40)

    removed = crud.delete_user(db, "1")

    assert removed == 3
    assert db.get(User, "1") is None
    assert db.scalars(select(UserGame.appid).where(UserGame.steamid == "1")).all() == []
    assert sorted(db.scalars(select(UserGame.appid).where(UserGame.steamid == "2")).all()) == [20, 40]
    assert db.get(User, "2") is not None


def test_the_shared_game_list_is_left_alone(db):
    _library(db, "1", 10, 20)
    crud.delete_user(db, "1")
    assert sorted(db.scalars(select(Game.appid)).all()) == [10, 20]


def test_deleting_an_unknown_user_does_nothing(db):
    _library(db, "1", 10)
    assert crud.delete_user(db, "nobody") is None
    assert db.get(User, "1") is not None


def test_a_user_without_games_can_be_deleted(db):
    crud.get_or_create_user(db, "1")
    assert crud.delete_user(db, "1") == 0
    assert db.get(User, "1") is None
