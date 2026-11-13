"""Load test for the pages people actually use: the library page, "Pick a random game" and "Apply".

Run from the project root, with the app's `.env`, as a module (the script imports the app's own code):

    poetry run python -m scripts.load_test seed --users 100 --games 1500       # make fake users with fake libraries
    # start the server with the rate limits OFF (see below), then:
    poetry run python -m scripts.load_test run --users 50 --duration 60        # 50 virtual people for a minute
    poetry run python -m scripts.load_test cleanup                             # remove everything `seed` made

Why the rate limits must be off: a load test is one machine, so one IP address,
and the per-IP limits (app/ratelimit.py) would answer 429 after a few seconds and the numbers would measure the limiter, not the app.
Start the server with RATELIMIT_ENABLED=false (PowerShell: `$env:RATELIMIT_ENABLED = "false"` before uvicorn).
`run` checks this before it starts and refuses otherwise, so a forgotten switch cannot produce a meaningless report.
Never leave that variable set anywhere else; docker-compose.prod.yml pins it to true and a test guards that.
Nginx's own per-IP limit (docker/nginx) would answer 429 as well, so point `--base-url` at uvicorn directly, not at Nginx.

What it does NOT test, on purpose:
- "Fetch my games" (the Steam sync).
  It calls Valve's API; a load test would hammer a third party's service from your address.
  The sync's own protections (cooldown, concurrency cap, bulk upsert) are covered by tests and by docs/ARCHITECTURE.md, section 5.
- Steam login, and anything behind Nginx or TLS.
  Those are measured by hand (docs/DEPLOYMENT.md).

What it does:
- `seed` creates fake users (SteamIDs that cannot belong to a real account, see FIRST_STEAMID) with fake games (appids that do not exist on Steam, see FIRST_APPID),
  then runs ANALYZE on PostgreSQL (see `refresh_statistics`: without it a run started right after the seed is many times slower).
- `run` forges a session cookie for each fake user with the app's own SESSION_SECRET_KEY (so it must be the same `.env` as the server's), then each virtual person loops:
  open the library page, pick a game, tick/untick a few games and press Apply, with a pause between actions.
  The mix and the pause are assumptions (ACTIONS, `--think`), not measurements of real behaviour: change them if you learn better.
- `cleanup` deletes the fake users and fake games, and only those.

Safety: the database and the target must be on this machine (localhost, 127.0.0.1 or ::1), and `cleanup` only touches the reserved ranges.
The numbers are the client's view, measured on the same machine that runs the server, so the load generator's own CPU is in them:
treat them as a comparison between configurations (pool sizes, workers) and as a way to find breakage, not as a promise about a production host.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import math
import random
import sys
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from itsdangerous import TimestampSigner
from sqlalchemy import delete, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.config import settings
from app.db import crud
from app.db.models import Game, User, UserGame, UserSession
from app.security import origin_of
from app.steam.client import Game as SteamGame

# Real individual SteamID64s start at 76561197960265728, so everything below that can never be a real account.
# 17 digits like a real one, because the app checks the shape (app/wallpaper/storage.py, app/account/export.py).
FIRST_STEAMID = 76561190000000001
MAX_USERS = 999_999
LAST_STEAMID = FIRST_STEAMID + MAX_USERS - 1
# Stored as the display name of every fake user, a second marker next to the reserved range: `cleanup` needs both to match.
LOADTEST_MARK = "LOADTEST"
# Steam's appids are far below this (millions); the column is a 32-bit integer, so stay under 2 147 483 647.
FIRST_APPID = 1_900_000_000

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

# What a virtual person does, and how often. An assumption: browsing the library dominates, picking is the point of the site, Apply is occasional.
ACTIONS: tuple[tuple[str, float], ...] = (("GET /", 0.5), ("POST /randomize", 0.3), ("POST /games/inclusion", 0.2))
EXPECTED_STATUS = 200


# --- Pure helpers (tested without a server) -------------------------------------------------------------------------------------------


def steamid_for(index: int) -> str:
    """The SteamID of fake user number `index` (0-based)."""
    if not 0 <= index < MAX_USERS:
        raise ValueError(f"user index must be 0..{MAX_USERS - 1}, got {index}")
    return str(FIRST_STEAMID + index)


def session_id_for(index: int) -> str:
    """The id of fake user `index`'s one sign-in row.
    Deterministic for the same reason as `owned_appids`: `seed` writes it, `run` puts it in the forged cookie."""
    return f"loadtest-{index}"


def owned_appids(index: int, games: int, pool: int) -> list[int]:
    """The appids of fake user `index`'s library: `games` consecutive appids of a ring of `pool`, starting at a user-specific place.

    Deterministic on purpose: `seed` and `run` both call it, so the running test needs no database to know which games a user owns (it sends Apply for real ones).
    Users overlap heavily (like real people who all own the popular games), and a ring keeps every user's appids distinct.
    """
    if not 1 <= games <= pool:
        raise ValueError("games must be between 1 and pool")
    start = (index * 7919) % pool  # 7919 is prime, so neighbouring users start far apart
    return [FIRST_APPID + (start + step) % pool for step in range(games)]


def session_cookie(steamid: str, secret: str, session_id: str) -> str:
    """The value of the `session` cookie the app would have issued, signed like Starlette's SessionMiddleware does.
    `session_id` must name a `user_sessions` row of that user (`seed` writes it), or the app does not accept the cookie.
    If Starlette changes its cookie format, tests/conftest.py (`login_as`) and this function are the two places to update."""
    payload = base64.b64encode(json.dumps({"steamid": steamid, "sid": session_id}).encode("utf-8"))
    return TimestampSigner(secret).sign(payload).decode("utf-8")


def percentile(sorted_values: Sequence[float], p: float) -> float:
    """The p-th percentile (0-100) of an ascending list, by the nearest-rank method: an actual observed value, never an interpolation. 0.0 for an empty list."""
    if not sorted_values:
        return 0.0
    rank = max(1, math.ceil(p / 100 * len(sorted_values)))
    return sorted_values[rank - 1]


def require_local(url: str, what: str) -> None:
    """Stop (exit code 2) unless `url` points at this machine.
    SQLite files count as local."""
    host = make_url(url).host if "://" in url and not url.startswith("http") else urlsplit(url).hostname
    if host is not None and host not in LOCAL_HOSTS:
        print(f"Refusing to use {what} on '{host}': this tool only runs against this machine (localhost, 127.0.0.1 or ::1).", file=sys.stderr)
        raise SystemExit(2)


# --- Seeding and cleaning up -----------------------------------------------------------------------------------------------------------


def seed(db: Session, users: int, games: int, pool: int, progress: bool = False) -> None:
    """Create `users` fake users with `games` fake games each.
    Safe to repeat: existing users and games are left as they are (the app's own upsert)."""
    owned_appids(0, games, pool)  # validates the numbers before anything is written
    for index in range(users):
        steamid = steamid_for(index)
        crud.get_or_create_user(db, steamid)
        crud.set_persona_name(db, steamid, LOADTEST_MARK)
        library = [SteamGame(appid, f"Load Test Game {appid - FIRST_APPID}") for appid in owned_appids(index, games, pool)]
        crud.upsert_owned_games(db, steamid, library)
        if db.get(UserSession, session_id_for(index)) is None:  # the cookie `run` forges names this row; without it every request would be refused
            db.add(UserSession(id=session_id_for(index), steamid=steamid, device="Load test"))
            db.commit()
        if progress and (index + 1) % 25 == 0:
            print(f"  seeded {index + 1}/{users} users", flush=True)


def refresh_statistics(db: Session) -> bool:
    """Run ANALYZE on the three tables `seed` fills (PostgreSQL only; returns whether it did).

    Why this matters, measured: a table that was just filled with 150,000 rows has no planner statistics until autovacuum analyses it (about a minute later at best),
    and a run that starts before that measures the planner's guesses, not the application.
    With the same data and the same server, a run started right after the seed gave ~10 requests/s with a 95th percentile of 14 s;
    after ANALYZE ~50 requests/s and under 1 s.
    A production database is analysed by autovacuum long before anyone notices, so this only removes an artefact of the test setup.
    (ANALYZE, unlike VACUUM, may run inside a transaction.)
    """
    if db.get_bind().dialect.name != "postgresql":
        return False
    tables = ", ".join(model.__tablename__ for model in (User, Game, UserGame))
    db.execute(text(f"ANALYZE {tables}"))
    db.commit()
    return True


def cleanup(db: Session) -> tuple[int, int]:
    """Delete the fake users (reserved SteamID range AND the LOADTEST display name) and the fake games.
    Returns (users deleted, games deleted)."""
    stmt = select(User.steamid).where(User.steamid.between(str(FIRST_STEAMID), str(LAST_STEAMID)), User.persona_name == LOADTEST_MARK)
    steamids = list(db.scalars(stmt))
    for steamid in steamids:
        crud.delete_user(db, steamid)
    # Shared rows, but these appids do not exist on Steam, so nobody else can own them.
    removed = db.execute(delete(Game).where(Game.appid >= FIRST_APPID))
    db.commit()
    return len(steamids), removed.rowcount or 0  # type: ignore[attr-defined]


# --- The load itself -------------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Plan:
    users: int
    duration: float  # seconds of load, after the ramp-up
    think: float  # mean pause between one person's actions, seconds
    ramp: float  # seconds over which the virtual people arrive
    games: int
    pool: int


@dataclass(frozen=True)
class Sample:
    action: str
    status: int  # 0 = no answer at all (connection error or timeout)
    seconds: float


async def _one_request(client: httpx.AsyncClient, action: str, cookie: str, origin: str, appids: list[int], rng: random.Random) -> Sample:
    headers = {"cookie": f"session={cookie}"}
    started = time.perf_counter()
    try:
        if action == "GET /":
            response = await client.get("/", headers=headers)
        elif action == "POST /randomize":
            response = await client.post("/randomize", headers={**headers, "origin": origin})
        else:
            picked = rng.sample(appids, k=min(6, len(appids)))
            body = {"include": picked[:3], "exclude": picked[3:]}
            response = await client.post("/games/inclusion", json=body, headers={**headers, "origin": origin})
        status = response.status_code
    except httpx.HTTPError:
        status = 0
    # The server re-issues the cookie on every response; this client sends its own header, so forget what it sent back.
    client.cookies.clear()
    return Sample(action, status, time.perf_counter() - started)


async def _virtual_person(index: int, plan: Plan, base_url: str, secret: str, origin: str, start_at: float, end_at: float, transport: httpx.AsyncBaseTransport | None) -> list[Sample]:
    rng = random.Random(index)
    cookie = session_cookie(steamid_for(index), secret, session_id_for(index))
    appids = owned_appids(index, plan.games, plan.pool)
    names = [name for name, _ in ACTIONS]
    weights = [weight for _, weight in ACTIONS]
    samples: list[Sample] = []
    # One client (so one connection pool) per person, like one browser per person.
    async with httpx.AsyncClient(base_url=base_url, timeout=30.0, transport=transport, trust_env=False) as client:
        await asyncio.sleep(max(0.0, start_at - time.monotonic()))
        while time.monotonic() < end_at:
            action = rng.choices(names, weights)[0]
            samples.append(await _one_request(client, action, cookie, origin, appids, rng))
            await asyncio.sleep(rng.uniform(0, 2 * plan.think))
    return samples


async def run_load(plan: Plan, base_url: str, secret: str, origin: str, transport: httpx.AsyncBaseTransport | None = None) -> tuple[list[Sample], float]:
    """Run the virtual people at once.
    Returns every sample and the wall-clock seconds the whole run took."""
    began = time.monotonic()
    end_at = began + plan.ramp + plan.duration
    tasks = [
        _virtual_person(index, plan, base_url, secret, origin, began + plan.ramp * index / max(1, plan.users), end_at, transport)
        for index in range(plan.users)
    ]
    per_person = await asyncio.gather(*tasks)
    return [sample for person in per_person for sample in person], time.monotonic() - began


async def preflight(base_url: str, secret: str, origin: str, transport: httpx.AsyncBaseTransport | None = None) -> str | None:
    """Check that the run will measure what it claims to.
    Returns the reason to stop, or None when everything is in order.

    Three things can silently ruin a load test, and each is checked:
    the server is not the app itself (Nginx answers /healthz with 404 and limits requests), the rate limits are still on (the report would measure the limiter),
    and the fake users do not exist or the secret differs (every request would be an anonymous visit, which is fast and proves nothing).
    """
    async with httpx.AsyncClient(base_url=base_url, timeout=10.0, transport=transport, trust_env=False) as client:
        try:
            health = await client.get("/healthz")
        except httpx.HTTPError as exc:
            return f"Cannot reach {base_url} ({type(exc).__name__}). Is the server running there?"
        if health.status_code == 404:
            return f"{base_url}/healthz answered 404: that looks like Nginx. Point --base-url at uvicorn itself (the app's own port)."
        if health.status_code != 200:
            return f"{base_url}/healthz answered {health.status_code}: the app or its database is not healthy, so a load test would measure the failure."

        # The login redirect is limited to 10 a minute per address (AUTH_LIMIT); it only redirects, and we do not follow it, so Steam is never contacted.
        # It is a POST from the sign-in form, which has to carry the terms box ("accept"), and like every POST it carries the origin.
        answers = [(await client.post("/auth/steam/login", data={"accept": "1"}, headers={"origin": origin})).status_code for _ in range(15)]
        if 429 in answers:
            return "The server is still rate limiting (HTTP 429). Restart it with RATELIMIT_ENABLED=false, otherwise the report would measure the limiter."

        cookie = session_cookie(steamid_for(0), secret, session_id_for(0))
        probe = await client.post("/games/inclusion", json={"include": [], "exclude": []}, headers={"cookie": f"session={cookie}", "origin": origin})
        if probe.status_code != 200:
            return (
                f"A forged login for fake user 0 was refused (HTTP {probe.status_code}). Did you run `seed`, against the same database, "
                "and does this .env have the same SESSION_SECRET_KEY as the server?"
            )
    return None


# --- The report ------------------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Summary:
    text: str
    error_rate: float
    worst_p95_ms: float


def summarize(samples: Sequence[Sample], elapsed: float) -> Summary:
    """The table, plus the two numbers the optional pass/fail thresholds compare against."""
    lines = [f"{'action':<24}{'requests':>9}{'errors':>8}{'p50 ms':>9}{'p95 ms':>9}{'p99 ms':>9}{'max ms':>9}"]
    worst_p95 = 0.0
    for action, _ in ACTIONS:
        mine = [s for s in samples if s.action == action]
        times = sorted(s.seconds * 1000 for s in mine)
        errors = sum(1 for s in mine if s.status != EXPECTED_STATUS)
        p95 = percentile(times, 95)
        worst_p95 = max(worst_p95, p95)
        lines.append(f"{action:<24}{len(mine):>9}{errors:>8}{percentile(times, 50):>9.1f}{p95:>9.1f}{percentile(times, 99):>9.1f}{(times[-1] if times else 0.0):>9.1f}")
    total = len(samples)
    failed = sum(1 for s in samples if s.status != EXPECTED_STATUS)
    statuses = ", ".join(f"{('no answer' if code == 0 else code)} x {count}" for code, count in sorted(Counter(s.status for s in samples).items()))
    rate = total / elapsed if elapsed > 0 else 0.0
    lines.append(f"\n{total} requests in {elapsed:.1f} s = {rate:.1f} requests/s; statuses: {statuses or 'none'}")
    if any(s.status == 503 for s in samples):
        lines.append("503 means the database did not answer in time (most likely the connection pool: see DB_POOL_SIZE, DB_MAX_OVERFLOW and PgBouncer's default_pool_size).")
    if any(s.status == 401 for s in samples):
        # Apply answers 401 to a visitor who is not signed in. Preflight only proves that the first fake user works.
        lines.append("401 means some virtual people were not signed in: --users is larger than the number you seeded, or the server's SESSION_SECRET_KEY differs.")
    return Summary("\n".join(lines), failed / total if total else 1.0, worst_p95)


# --- Command line ----------------------------------------------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    seeding = sub.add_parser("seed", help="create fake users with fake libraries")
    seeding.add_argument("--users", type=int, default=100)
    seeding.add_argument("--games", type=int, default=1500, help="games per user (default 1500; real libraries range from a handful to several thousand)")
    seeding.add_argument("--pool", type=int, default=None, help="how many different fake games exist (default: 3 x --games)")

    running = sub.add_parser("run", help="run the load")
    running.add_argument("--base-url", default="http://127.0.0.1:8000", help="uvicorn itself, not Nginx (default http://127.0.0.1:8000)")
    running.add_argument("--users", type=int, default=50, help="virtual people at once (at most the number seeded)")
    running.add_argument("--duration", type=float, default=30.0, help="seconds of load after the ramp-up")
    running.add_argument("--ramp", type=float, default=5.0, help="seconds over which the virtual people arrive")
    running.add_argument("--think", type=float, default=1.0, help="mean pause between one person's actions, seconds (default 1.0)")
    running.add_argument("--games", type=int, default=1500, help="must match what was seeded")
    running.add_argument("--pool", type=int, default=None, help="must match what was seeded (default: 3 x --games)")
    running.add_argument("--max-error-rate", type=float, default=None, help="exit with code 1 if more than this fraction of requests fail, e.g. 0.01")
    running.add_argument("--max-p95-ms", type=float, default=None, help="exit with code 1 if any action's 95th percentile is slower than this")

    sub.add_parser("cleanup", help="delete the fake users and games")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)

    if args.command in ("seed", "cleanup"):
        require_local(settings.database_url, "the database")
        from app.db.session import SessionLocal  # imported here: building the engine is pointless for `run`

        with SessionLocal() as db:
            if args.command == "cleanup":
                users, games = cleanup(db)
                print(f"Deleted {users} fake users and {games} fake games.")
                return 0
            pool = args.pool or 3 * args.games
            print(f"Seeding {args.users} users x {args.games} games (pool of {pool}) ...")
            seed(db, args.users, args.games, pool, progress=True)
            if refresh_statistics(db):
                print("  analysed the tables (PostgreSQL's planner needs fresh statistics, or the first minutes of a run measure its guesses)")
            print("Done. Remove it all later with: python -m scripts.load_test cleanup")
            return 0

    require_local(args.base_url, "--base-url")
    pool = args.pool or 3 * args.games
    plan = Plan(args.users, args.duration, args.think, args.ramp, args.games, pool)
    origin = origin_of(settings.app_base_url)  # the Origin the app's cross-site check expects (app/security.py), whatever address we connect to

    problem = asyncio.run(preflight(args.base_url, settings.session_secret_key, origin))
    if problem:
        print(f"Not running: {problem}", file=sys.stderr)
        return 2

    print(f"{plan.users} virtual people, {plan.ramp:.0f} s ramp-up + {plan.duration:.0f} s of load, mean pause {plan.think} s, against {args.base_url} ...")
    samples, elapsed = asyncio.run(run_load(plan, args.base_url, settings.session_secret_key, origin))
    summary = summarize(samples, elapsed)
    print(summary.text)

    if args.max_error_rate is not None and summary.error_rate > args.max_error_rate:
        print(f"FAILED: error rate {summary.error_rate:.3f} is above {args.max_error_rate}", file=sys.stderr)
        return 1
    if args.max_p95_ms is not None and summary.worst_p95_ms > args.max_p95_ms:
        print(f"FAILED: slowest 95th percentile {summary.worst_p95_ms:.0f} ms is above {args.max_p95_ms:.0f} ms", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
