"""The stale content-warning purge (app/doesthedogdie/purge_stale.py): what is deleted, what is kept, and the guards."""

import datetime

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import crud
from app.db.models import Game, GameContentFlag
from app.db.session import Base
from app.doesthedogdie import logic
from app.doesthedogdie import purge_stale as purge

NOW = datetime.datetime(2027, 6, 1, 12, 0, 0)
DAY = datetime.timedelta(days=1)


@pytest.fixture
def factory(monkeypatch):
    """Three games with counts: 40 days old, exactly 30 days old and 1 day old."""
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    monkeypatch.setattr(purge, "SessionLocal", session_factory)
    monkeypatch.setattr(purge.crud, "utcnow", lambda: NOW)
    with session_factory() as db:
        for appid, age in ((1, 40 * DAY), (2, 30 * DAY), (3, DAY)):
            db.add(Game(appid=appid, name=f"G{appid}"))
            db.commit()
            crud.save_content_flags(db, appid, {topic: (4, 0) for topic in logic.ALL_TOPIC_IDS}, 5)
            for row in db.scalars(select(GameContentFlag).where(GameContentFlag.appid == appid)):
                row.fetched_at = NOW - age
            db.commit()
    yield session_factory
    engine.dispose()


def _games_left(factory):
    with factory() as db:
        return sorted({row.appid for row in db.scalars(select(GameContentFlag))})


def test_a_dry_run_counts_and_changes_nothing(factory, capsys):
    assert purge.main([]) == 0

    out = capsys.readouterr().out
    assert ": 1." in out and "Dry run" in out  # only the 40-day-old game is older than 30 days
    assert _games_left(factory) == [1, 2, 3]


def test_execute_deletes_only_what_is_older_than_the_limit(factory, capsys):
    assert purge.main(["--execute"]) == 0

    assert _games_left(factory) == [2, 3]  # exactly 30 days old is not older than 30 days
    assert f"Deleted {len(logic.ALL_TOPIC_IDS)} row(s) of 1 game(s)" in capsys.readouterr().out


def test_running_it_twice_is_harmless(factory):
    purge.main(["--execute"])

    assert purge.main(["--execute"]) == 0
    assert _games_left(factory) == [2, 3]


def test_a_shorter_period_is_allowed_for_deleting(factory):
    assert purge.main(["--execute", "--days", "10"]) == 0

    assert _games_left(factory) == [3]


def test_deleting_with_a_longer_period_than_their_terms_allow_is_refused(factory, capsys):
    assert purge.main(["--execute", "--days", "60"]) == 1

    assert "terms" in capsys.readouterr().err
    assert _games_left(factory) == [1, 2, 3]


def test_a_longer_period_is_fine_for_a_dry_run(factory):
    assert purge.main(["--days", "60"]) == 0


def test_a_nonsense_period_is_refused(factory):
    assert purge.main(["--days", "0"]) == 1


def test_appid_deletes_that_game_only_whatever_its_age(factory, capsys):
    assert purge.main(["--appid", "3", "--execute"]) == 0  # the 1-day-old one: age plays no part

    assert _games_left(factory) == [1, 2]
    assert f"Deleted {len(logic.ALL_TOPIC_IDS)} row(s) of 1 game(s)" in capsys.readouterr().out


def test_all_deletes_every_game(factory, capsys):
    assert purge.main(["--all", "--execute"]) == 0

    assert _games_left(factory) == []
    assert f"Deleted {3 * len(logic.ALL_TOPIC_IDS)} row(s) of 3 game(s)" in capsys.readouterr().out


def test_appid_and_all_are_a_dry_run_without_execute(factory, capsys):
    assert purge.main(["--all"]) == 0
    assert "Dry run" in capsys.readouterr().out
    assert purge.main(["--appid", "1"]) == 0
    out = capsys.readouterr().out
    assert "(appid 1): 1." in out and "Dry run" in out
    assert _games_left(factory) == [1, 2, 3]


def test_appid_of_a_game_without_counts_deletes_nothing(factory, capsys):
    assert purge.main(["--appid", "99", "--execute"]) == 0

    assert _games_left(factory) == [1, 2, 3]
    assert "Deleted 0 row(s) of 0 game(s)" in capsys.readouterr().out


def test_appid_and_all_cannot_be_combined(factory):
    with pytest.raises(SystemExit):
        purge.main(["--all", "--appid", "1", "--execute"])
    assert _games_left(factory) == [1, 2, 3]


def test_a_forced_delete_is_not_blocked_by_the_age_guard(factory):
    # --days only guards the by-age mode; "forget everything" can never keep data too long
    assert purge.main(["--all", "--execute", "--days", "30"]) == 0
    assert _games_left(factory) == []
