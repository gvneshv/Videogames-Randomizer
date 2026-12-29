"""The achievement rules against a real database: counting, awarding (never lowering), event badges, notices and what the page is told."""

import datetime

import pytest
from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.achievements import service
from app.db import crud
from app.db.models import User, UserAchievement
from app.db.session import Base
from app.steam.client import Game as SteamGame

ME = "76561198000000001"
NOW = datetime.datetime(2026, 12, 26, 12, 0, 0)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _user(db, **values):
    crud.get_or_create_user(db, ME)
    if values:
        db.execute(update(User).where(User.steamid == ME).values(**values))
        db.commit()


def _held(db):
    return {row.key: row for row in db.scalars(select(UserAchievement).where(UserAchievement.steamid == ME))}


def test_counters_count_every_game_hidden_ones_too_and_the_completed_ones(db):
    _user(db)
    crud.upsert_owned_games(db, ME, [SteamGame(appid=n, name=f"Game {n}") for n in (10, 20, 30)])
    crud.set_hidden(db, ME, [30], True)

    values = service.counters(db, ME, NOW)

    assert values["library"] == 3 and values["completed"] == 0 and values["wishlist"] == 0


def test_refresh_awards_the_step_the_counters_reach_and_never_lowers_it(db):
    _user(db, promises_kept=27)
    service.refresh(db, ME, NOW)
    assert _held(db)["kept"].tier == 4

    db.execute(update(User).where(User.steamid == ME).values(promises_kept=3))
    db.commit()
    service.refresh(db, ME, NOW)

    assert _held(db)["kept"].tier == 4


def test_a_higher_step_clears_the_seen_mark_so_the_person_is_told(db):
    _user(db, promises_kept=1)
    service.refresh(db, ME, NOW)
    service.mark_seen(db, ME, ["kept"], NOW)
    assert _held(db)["kept"].seen_at is not None

    db.execute(update(User).where(User.steamid == ME).values(promises_kept=5))
    db.commit()
    service.refresh(db, ME, NOW)

    assert _held(db)["kept"].tier == 2 and _held(db)["kept"].seen_at is None


def test_mark_seen_only_touches_the_named_unannounced_badges_of_this_person(db):
    _user(db, promises_kept=1, promises_broken=1)
    service.refresh(db, ME, NOW)

    assert service.mark_seen(db, ME, ["kept", "nonsense"], NOW) == 1
    assert service.mark_seen(db, ME, ["kept"], NOW) == 0
    assert _held(db)["broken"].seen_at is None
    assert service.mark_seen(db, ME, [], NOW) == 0


def test_grant_is_true_once_and_refuses_a_counted_badge(db):
    _user(db)
    assert service.grant(db, ME, "first_pick") is True
    assert service.grant(db, ME, "first_pick") is False
    with pytest.raises(ValueError):
        service.grant(db, ME, "kept")
    with pytest.raises(KeyError):
        service.grant(db, ME, "nope")


def test_the_fifth_press_during_the_cooldown_earns_the_impatient_badge(db):
    _user(db)
    for _ in range(4):
        service.count_cooldown_hit(db, ME)
    service.refresh(db, ME, NOW)
    assert "impatient" not in _held(db)

    service.count_cooldown_hit(db, ME)
    service.refresh(db, ME, NOW)

    assert _held(db)["impatient"].tier == 1


def test_years_badge_follows_the_account_age(db):
    _user(db, created_at=NOW - datetime.timedelta(days=800))
    service.refresh(db, ME, NOW)
    assert _held(db)["years"].tier == 2


def test_describe_lists_only_what_is_earned_in_catalogue_order_with_progress_to_the_next_step_only(db):
    _user(db, promises_kept=27, promises_broken=0)
    service.grant(db, ME, "first_pick")
    values = service.refresh(db, ME, NOW)

    shown = service.describe(db, ME, values)

    assert [item["key"] for item in shown][:1] == ["kept"]
    kept = shown[0]
    assert kept["tier"] == 4 and kept["tiers"] == 9 and kept["new"] is True and kept["top"] is False
    assert kept["progress"]["current"] == 27 and kept["progress"]["next_at"] == 50 and kept["progress"]["unit"]
    pick = next(item for item in shown if item["key"] == "first_pick")
    assert pick["progress"] is None and pick["tiers"] == 1
    assert "broken" not in {item["key"] for item in shown}


def test_the_top_step_has_no_progress_and_is_marked_top(db):
    _user(db, promises_kept=5000)
    values = service.refresh(db, ME, NOW)

    kept = next(item for item in service.describe(db, ME, values) if item["key"] == "kept")

    assert kept["tier"] == 9 and kept["top"] is True and kept["progress"] is None


def test_a_stored_step_beyond_the_catalogue_is_clamped_and_an_unknown_key_skipped(db):
    _user(db)
    db.add_all([UserAchievement(steamid=ME, key="kept", tier=99, earned_at=NOW), UserAchievement(steamid=ME, key="gone", tier=1, earned_at=NOW)])
    db.commit()

    shown = service.describe(db, ME, {})

    assert [(item["key"], item["tier"]) for item in shown] == [("kept", 9)]


def test_deleting_the_account_removes_its_achievements(db):
    _user(db, promises_kept=1)
    service.refresh(db, ME, NOW)
    assert _held(db)

    crud.delete_user(db, ME)

    assert _held(db) == {}
