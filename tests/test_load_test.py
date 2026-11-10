"""The load-test tool (scripts/load_test.py).

Three kinds of check: the pure helpers (ids, percentiles, the forged cookie), the safety rules (this machine only, only its own fake data, no meaningless run),
and one end-to-end run against the real app in this process, so a change to the cookie format, the origin check or a route breaks here and not on the day of the test.
The test run itself pins RATELIMIT_ENABLED=true (tests/conftest.py);
the end-to-end tests switch the limiter off for their own duration, as an operator would for a real run.
"""

import base64
import json

import httpx
import pytest
from itsdangerous import TimestampSigner
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import crud
from app.db.models import Game, User, UserGame
from app.db.session import Base, get_db
from app.main import app
from app.ratelimit import limiter
from app.steam.client import Game as SteamGame
from scripts import load_test as lt  # `scripts/` has no __init__.py: a namespace package, importable from the project root (pytest's pythonpath)

SECRET = "test-secret"  # tests/conftest.py
ORIGIN = "http://localhost:8000"  # APP_BASE_URL of the forced test environment
REAL_STEAMID = "76561198000000001"  # a plausible real account: outside the reserved range


@pytest.fixture
def anyio_backend():
    """The async tests below run on asyncio only (trio is not installed)."""
    return "asyncio"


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
def served(tmp_path):
    """The real app on a file database, seeded with 3 fake users, reachable through an in-process transport.

    A file and a session per request (like production) instead of one shared session: the virtual people run at the same time.
    """
    engine = create_engine(f"sqlite:///{tmp_path / 'load.db'}", connect_args={"check_same_thread": False, "timeout": 30})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)

    def per_request_session():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    with factory() as seeding:
        lt.seed(seeding, users=3, games=8, pool=20)
    app.dependency_overrides[get_db] = per_request_session
    try:
        yield httpx.ASGITransport(app=app)
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.fixture
def limits_off():
    limiter.enabled = False
    try:
        yield
    finally:
        limiter.enabled = True


# --- The pure helpers -----------------------------------------------------------------------------------------------------------------


def test_fake_steamids_look_like_real_ones_but_can_never_be_real():
    ids = [lt.steamid_for(i) for i in (0, 1, lt.MAX_USERS - 1)]
    for steamid in ids:
        assert steamid.isdigit() and len(steamid) == 17  # the shape the app insists on (app/wallpaper/storage.py)
        assert int(steamid) < 76561197960265728  # the first possible real individual account


def test_a_user_index_outside_the_reserved_range_is_refused():
    for bad in (-1, lt.MAX_USERS):
        with pytest.raises(ValueError):
            lt.steamid_for(bad)


def test_a_fake_library_has_the_asked_number_of_distinct_fake_appids():
    appids = lt.owned_appids(7, games=50, pool=120)

    assert len(appids) == len(set(appids)) == 50
    assert all(lt.FIRST_APPID <= a < lt.FIRST_APPID + 120 for a in appids)
    assert max(appids) < 2**31  # the column is a 32-bit integer
    assert appids == lt.owned_appids(7, games=50, pool=120)  # deterministic: `run` relies on knowing what `seed` made


def test_neighbouring_users_own_different_libraries_but_overlap():
    first, second = set(lt.owned_appids(0, 50, 120)), set(lt.owned_appids(1, 50, 120))

    assert first != second and first & second


@pytest.mark.parametrize("games, pool", [(0, 10), (11, 10), (-1, 10)])
def test_a_library_larger_than_the_pool_is_refused(games, pool):
    with pytest.raises(ValueError):
        lt.owned_appids(0, games, pool)


def test_percentiles_are_observed_values_by_the_nearest_rank_rule():
    values = [float(n) for n in range(1, 11)]

    assert lt.percentile(values, 50) == 5.0
    assert lt.percentile(values, 95) == 10.0
    assert lt.percentile(values, 10) == 1.0
    assert lt.percentile(values, 100) == 10.0
    assert lt.percentile([], 95) == 0.0


def test_the_forged_cookie_is_the_signed_session_the_app_reads():
    value = lt.session_cookie("76561190000000001", 3, SECRET, "loadtest-1")

    payload = TimestampSigner(SECRET).unsign(value)  # raises if the signature is wrong
    assert json.loads(base64.b64decode(payload)) == {"steamid": "76561190000000001", "sv": 3, "sid": "loadtest-1"}


# --- Safety -----------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    ["http://example.com", "https://my-site.example/", "http://203.0.113.5:8000", "postgresql+psycopg://u:p@db.internal:5432/x", "postgresql+psycopg://u:p@10.0.0.5/x"],
)
def test_a_target_that_is_not_this_machine_is_refused(url, capsys):
    with pytest.raises(SystemExit) as stopped:
        lt.require_local(url, "the target")

    assert stopped.value.code == 2
    assert "only runs against this machine" in capsys.readouterr().err


@pytest.mark.parametrize(
    "url",
    ["http://127.0.0.1:8000", "http://localhost:8000", "http://[::1]:8000", "sqlite:///./gamepicker.db", "sqlite:///:memory:", "postgresql+psycopg://u:p@127.0.0.1:6432/x"],
)
def test_this_machine_is_accepted(url):
    lt.require_local(url, "the target")


def test_run_refuses_a_remote_server_before_doing_anything(capsys):
    with pytest.raises(SystemExit) as stopped:
        lt.main(["run", "--base-url", "https://example.com"])

    assert stopped.value.code == 2
    assert "--base-url" in capsys.readouterr().err


def test_cleanup_deletes_only_fake_users_and_fake_games(db):
    lt.seed(db, users=3, games=5, pool=12)
    crud.get_or_create_user(db, REAL_STEAMID)
    crud.set_persona_name(db, REAL_STEAMID, "A Real Person")
    crud.upsert_owned_games(db, REAL_STEAMID, [SteamGame(440, "Team Fortress 2")])
    # A user inside the reserved range that is NOT marked as a load-test user (someone's own experiment): both markers must match.
    unmarked = lt.steamid_for(500)
    crud.get_or_create_user(db, unmarked)
    crud.set_persona_name(db, unmarked, "Somebody else")

    distinct_fake_games = len({appid for index in range(3) for appid in lt.owned_appids(index, 5, 12)})  # the users overlap, so fewer than 3 x 5

    users, games = lt.cleanup(db)

    assert (users, games) == (3, distinct_fake_games)
    remaining = set(db.scalars(select(User.steamid)))
    assert remaining == {REAL_STEAMID, unmarked}
    assert set(db.scalars(select(Game.appid))) == {440}
    assert db.scalar(select(func.count()).select_from(UserGame)) == 1


def test_seed_gives_every_fake_user_the_asked_library_and_the_marker(db):
    lt.seed(db, users=4, games=6, pool=15)

    for index in range(4):
        steamid = lt.steamid_for(index)
        assert crud.get_persona_name(db, steamid) == lt.LOADTEST_MARK
        assert sorted(g.appid for g in crud.get_user_games(db, steamid)) == sorted(lt.owned_appids(index, 6, 15))


def test_seeding_twice_changes_nothing(db):
    lt.seed(db, users=2, games=4, pool=9)
    before = db.scalar(select(func.count()).select_from(UserGame))

    lt.seed(db, users=2, games=4, pool=9)

    assert db.scalar(select(func.count()).select_from(UserGame)) == before == 8


class _RecordingSession:
    """Stands in for a Session: remembers what was executed and which database dialect it claims to talk to."""

    def __init__(self, dialect: str):
        self._dialect = dialect
        self.statements: list[str] = []
        self.commits = 0

    def get_bind(self):
        return type("Bind", (), {"dialect": type("Dialect", (), {"name": self._dialect})()})()

    def execute(self, statement):
        self.statements.append(str(statement))

    def commit(self):
        self.commits += 1


def test_postgresql_gets_fresh_statistics_for_every_table_the_seed_fills():
    session = _RecordingSession("postgresql")

    assert lt.refresh_statistics(session) is True  # type: ignore[arg-type]

    assert session.statements == ["ANALYZE users, games, user_games"]
    assert session.commits == 1


def test_other_databases_are_left_alone_by_the_statistics_step():
    session = _RecordingSession("sqlite")

    assert lt.refresh_statistics(session) is False  # type: ignore[arg-type]

    assert session.statements == [] and session.commits == 0


def test_the_seed_command_refreshes_statistics_after_filling_the_tables(monkeypatch, capsys):
    """The command, not only the helper: `seed` must call the statistics step AFTER the fake users exist, and say so."""
    calls: list[str] = []
    monkeypatch.setattr(lt, "seed", lambda *args, **kwargs: calls.append("seed"))
    monkeypatch.setattr(lt, "refresh_statistics", lambda db: calls.append("analyse") or True)
    monkeypatch.setattr("app.db.session.SessionLocal", lambda: _NoOpSession())

    assert lt.main(["seed", "--users", "2", "--games", "3"]) == 0

    assert calls == ["seed", "analyse"]
    assert "analysed the tables" in capsys.readouterr().out


class _NoOpSession:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


# --- The report -------------------------------------------------------------------------------------------------------------------------


def test_the_summary_counts_errors_and_reports_the_slowest_95th_percentile():
    samples = [lt.Sample("GET /", 200, 0.010)] * 18 + [lt.Sample("GET /", 503, 0.5), lt.Sample("POST /randomize", 0, 30.0)]

    summary = lt.summarize(samples, elapsed=10.0)

    assert summary.error_rate == pytest.approx(2 / 20)
    assert summary.worst_p95_ms == pytest.approx(30000.0)
    assert "20 requests in 10.0 s = 2.0 requests/s" in summary.text
    assert "no answer x 1" in summary.text and "503 x 1" in summary.text
    assert "connection pool" in summary.text  # a 503 comes with the likely reason
    assert "not signed in" not in summary.text  # ... and no 401 hint without a 401


def test_a_401_is_explained_as_more_people_than_seeded_users():
    summary = lt.summarize([lt.Sample("POST /games/inclusion", 401, 0.01), lt.Sample("GET /", 200, 0.01)], elapsed=1.0)

    assert "--users is larger than the number you seeded" in summary.text
    assert "connection pool" not in summary.text  # each hint appears only for its own status


def test_an_empty_run_counts_as_failed_not_as_perfect():
    assert lt.summarize([], elapsed=1.0).error_rate == 1.0


# --- Preflight: a run that would prove nothing must not start ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_server_that_still_rate_limits_is_refused(served):
    problem = await lt.preflight("http://testserver", SECRET, ORIGIN, served)

    assert problem is not None and "RATELIMIT_ENABLED=false" in problem


@pytest.mark.anyio
async def test_a_server_with_unseeded_users_or_another_secret_is_refused(served, limits_off):
    problem = await lt.preflight("http://testserver", "some-other-secret", ORIGIN, served)

    assert problem is not None and "seed" in problem and "SESSION_SECRET_KEY" in problem


@pytest.mark.anyio
async def test_nginx_in_front_is_recognised_by_its_404_for_healthz():
    nginx_like = httpx.MockTransport(lambda request: httpx.Response(404))

    problem = await lt.preflight("http://testserver", SECRET, ORIGIN, nginx_like)

    assert problem is not None and "Nginx" in problem


@pytest.mark.anyio
async def test_an_unhealthy_app_is_refused():
    broken = httpx.MockTransport(lambda request: httpx.Response(503))

    problem = await lt.preflight("http://testserver", SECRET, ORIGIN, broken)

    assert problem is not None and "503" in problem


@pytest.mark.anyio
async def test_a_ready_server_passes_preflight(served, limits_off):
    assert await lt.preflight("http://testserver", SECRET, ORIGIN, served) is None


# --- End to end -------------------------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_virtual_people_get_real_answers_from_the_real_app(served, limits_off):
    """Every request must be a 200 for a signed-in, seeded user: that proves the forged cookie, the Origin header and the Apply payload are all accepted."""
    plan = lt.Plan(users=3, duration=1.0, think=0.02, ramp=0.1, games=8, pool=20)

    samples, elapsed = await lt.run_load(plan, "http://testserver", SECRET, ORIGIN, served)

    assert len(samples) >= 20
    assert {s.status for s in samples} == {200}
    assert {s.action for s in samples} == {name for name, _ in lt.ACTIONS}
    assert elapsed >= 1.0


@pytest.mark.anyio
async def test_a_wrong_secret_would_be_visible_as_failed_applies(served, limits_off):
    """If the cookie were not accepted, Apply answers 401 (anonymous): the report must show errors, not a flattering table."""
    plan = lt.Plan(users=2, duration=0.5, think=0.02, ramp=0.1, games=8, pool=20)

    samples, _ = await lt.run_load(plan, "http://testserver", "wrong-secret", ORIGIN, served)

    assert any(s.action == "POST /games/inclusion" and s.status == 401 for s in samples)
    assert lt.summarize(samples, 1.0).error_rate > 0
