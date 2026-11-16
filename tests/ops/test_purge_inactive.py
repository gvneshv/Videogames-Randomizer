"""The inactive-account purge (app/account/purge_inactive.py): what it deletes, what it never does, and the guards that stop a slip."""

import argparse
import datetime

import pytest
from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.account import purge_inactive as purge
from app.config import settings
from app.db import crud
from app.db.models import User, UserGame
from app.db.session import Base
from app.steam.client import Game as SteamGame
from app.wallpaper.storage import wallpaper_path

NOW = datetime.datetime(2027, 6, 1, 12, 0, 0)
DAY = datetime.timedelta(days=1)
OLD, MID, NEW, UNKNOWN = "76561198000000001", "76561198000000002", "76561198000000003", "76561198000000004"


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Four users: unused for 400 days, for 300, seen yesterday, and one with no date at all; each with a game and a wallpaper."""
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(purge, "SessionLocal", factory)
    monkeypatch.setattr(purge.crud, "utcnow", lambda: NOW)
    monkeypatch.setattr(settings, "media_dir", str(tmp_path / "media"))
    ages = {OLD: NOW - 400 * DAY, MID: NOW - 300 * DAY, NEW: NOW - DAY, UNKNOWN: None}
    with factory() as db:
        for steamid, seen in ages.items():
            crud.get_or_create_user(db, steamid)
            crud.upsert_owned_games(db, steamid, [SteamGame(appid=10, name="A")])
            db.execute(update(User).where(User.steamid == steamid).values(last_seen=seen))
            db.commit()
            path = wallpaper_path(steamid)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"jpeg")
    yield factory
    engine.dispose()


def _exists(factory, steamid) -> bool:
    with factory() as db:
        return db.get(User, steamid) is not None


def _args(**overrides) -> argparse.Namespace:
    values = {"days": 365, "execute": False, "notice_published": None, "limit": 500}
    values.update(overrides)
    return argparse.Namespace(**values)


EXECUTE = {"execute": True, "notice_published": "2027-04-01"}  # published long enough ago for NOW


# --- guards (pure) ---------------------------------------------------------------------------------------------------------------------


def test_a_dry_run_needs_nothing_else():
    assert purge.check_guards(_args(), NOW.date()) is None
    assert purge.check_guards(_args(days=30), NOW.date()) is None  # previewing a shorter period is allowed


def test_deleting_needs_the_date_of_the_notice():
    assert "notice-published" in (purge.check_guards(_args(execute=True), NOW.date()) or "")


def test_the_notice_must_be_a_real_date():
    assert "not a date" in (purge.check_guards(_args(execute=True, notice_published="soon"), NOW.date()) or "")


def test_the_notice_must_be_at_least_thirty_days_old():
    today = datetime.date(2027, 6, 1)
    assert purge.check_guards(_args(execute=True, notice_published="2027-05-02"), today) is None  # exactly 30 days
    refused = purge.check_guards(_args(execute=True, notice_published="2027-05-03"), today)  # 29 days
    assert refused and "2027-06-02" in refused


def test_a_future_notice_is_refused():
    assert purge.check_guards(_args(execute=True, notice_published="2027-07-01"), NOW.date())


def test_deleting_needs_the_full_period():
    refused = purge.check_guards(_args(days=364, **EXECUTE), NOW.date())
    assert refused and "365" in refused
    assert purge.check_guards(_args(days=365, **EXECUTE), NOW.date()) is None


@pytest.mark.parametrize("override", [{"days": 0}, {"limit": 0}, {"days": -5}])
def test_nonsense_numbers_are_refused(override):
    assert purge.check_guards(_args(**override), NOW.date())


# --- the run ---------------------------------------------------------------------------------------------------------------------------


def test_a_dry_run_deletes_nothing_and_says_what_it_would(world, capsys):
    code = purge.main([])

    out = capsys.readouterr().out
    assert code == 0
    assert all(_exists(world, s) for s in (OLD, MID, NEW, UNKNOWN))
    assert wallpaper_path(OLD).exists()
    assert OLD in out and MID not in out and NEW not in out  # only the account unused for more than a year is listed
    assert "Dry run: nothing was deleted" in out


def test_executing_deletes_the_inactive_account_its_games_and_its_wallpaper(world, capsys):
    code = purge.main(["--execute", "--notice-published", "2027-04-01"])

    assert code == 0
    assert not _exists(world, OLD) and not wallpaper_path(OLD).exists()
    with world() as db:
        assert db.scalars(select(UserGame).where(UserGame.steamid == OLD)).all() == []
    assert OLD in capsys.readouterr().out


def test_executing_leaves_everyone_else_alone(world):
    purge.main(["--execute", "--notice-published", "2027-04-01"])

    for steamid in (MID, NEW, UNKNOWN):
        assert _exists(world, steamid) and wallpaper_path(steamid).exists()
        with world() as db:
            assert len(db.scalars(select(UserGame).where(UserGame.steamid == steamid)).all()) == 1


def test_an_account_with_no_date_is_reported_and_never_deleted(world, capsys):
    purge.main(["--days", "1", "--execute", "--notice-published", "2027-04-01"])  # refused: days < 365, so nothing at all happens
    assert _exists(world, UNKNOWN)

    code = purge.main([])
    out = capsys.readouterr().out
    assert code == 0 and "1 account(s) have no last-seen date" in out and UNKNOWN not in out


def test_the_boundary_account_exactly_a_period_old_stays(world):
    """`last_seen < cutoff`: an account seen exactly 365 days ago is not yet inactive."""
    with world() as db:
        db.execute(update(User).where(User.steamid == MID).values(last_seen=NOW - 365 * DAY))
        db.commit()

    purge.main(["--execute", "--notice-published", "2027-04-01"])
    assert _exists(world, MID)

    with world() as db:
        db.execute(update(User).where(User.steamid == MID).values(last_seen=NOW - 365 * DAY - datetime.timedelta(seconds=1)))
        db.commit()
    purge.main(["--execute", "--notice-published", "2027-04-01"])
    assert not _exists(world, MID)


def test_a_refused_run_changes_nothing_and_exits_with_one(world, capsys):
    code = purge.main(["--execute"])

    assert code == 1 and "notice-published" in capsys.readouterr().err
    assert _exists(world, OLD)


def test_the_limit_bounds_one_run_and_the_rest_wait(world, capsys):
    with world() as db:
        db.execute(update(User).where(User.steamid == MID).values(last_seen=NOW - 500 * DAY))
        db.commit()

    purge.main(["--execute", "--notice-published", "2027-04-01", "--limit", "1"])

    out = capsys.readouterr().out
    assert not _exists(world, MID)  # the longest-inactive goes first
    assert _exists(world, OLD)
    assert "1 more are waiting" in out
    purge.main(["--execute", "--notice-published", "2027-04-01"])
    assert not _exists(world, OLD)


def test_someone_who_came_back_since_the_list_was_made_is_left_alone(world, monkeypatch, capsys):
    real = purge.crud.find_inactive_users

    def list_then_return(db, cutoff, limit):
        rows = real(db, cutoff, limit)
        crud.touch_last_seen(db, OLD, NOW)  # the owner signs in between listing and deleting
        return rows

    monkeypatch.setattr(purge.crud, "find_inactive_users", list_then_return)

    code = purge.main(["--execute", "--notice-published", "2027-04-01"])

    assert code == 0
    assert _exists(world, OLD) and wallpaper_path(OLD).exists()  # not even the wallpaper is touched
    assert "came back" in capsys.readouterr().out


def test_a_failure_part_way_exits_with_two_and_is_safe_to_repeat(world, monkeypatch, capsys):
    calls = {"n": 0}
    real = purge.crud.delete_user_if_inactive

    def fail_once(db, steamid, cutoff):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("disk full")
        return real(db, steamid, cutoff)

    monkeypatch.setattr(purge.crud, "delete_user_if_inactive", fail_once)

    assert purge.main(["--execute", "--notice-published", "2027-04-01"]) == 2
    assert "safe to repeat" in capsys.readouterr().err
    assert _exists(world, OLD)

    assert purge.main(["--execute", "--notice-published", "2027-04-01"]) == 0
    assert not _exists(world, OLD)


def test_listing_and_counting_agree_on_the_boundary(world):
    """Exactly at the cutoff is not inactive, for the list and for the count alike (the run's own re-check would hide a list that got this wrong)."""
    cutoff = NOW - 365 * DAY
    with world() as db:
        db.execute(update(User).where(User.steamid == MID).values(last_seen=cutoff))
        db.commit()
        assert [s for s, _ in crud.find_inactive_users(db, cutoff, 10)] == [OLD]
        assert crud.count_inactive_users(db, cutoff) == 1


def test_a_dry_run_lists_a_few_and_counts_the_rest(world, capsys):
    with world() as db:
        for number in range(30):
            steamid = f"7656119800001{number:04d}"
            crud.get_or_create_user(db, steamid)
            db.execute(update(User).where(User.steamid == steamid).values(last_seen=NOW - 500 * DAY))
        db.commit()

    purge.main([])

    out = capsys.readouterr().out
    assert out.count("\n  7656119") == purge.PREVIEW_ROWS  # the header line also says "last seen", so count the account lines
    assert "and 11 more" in out  # 31 inactive (the fixture's OLD plus 30), 20 shown


def test_the_delete_helper_refuses_an_active_or_unknown_account(world):
    with world() as db:
        cutoff = NOW - 365 * DAY
        assert crud.delete_user_if_inactive(db, NEW, cutoff) is None
        assert crud.delete_user_if_inactive(db, UNKNOWN, cutoff) is None
        assert crud.delete_user_if_inactive(db, "nobody", cutoff) is None
        assert crud.delete_user_if_inactive(db, OLD, cutoff) == 1