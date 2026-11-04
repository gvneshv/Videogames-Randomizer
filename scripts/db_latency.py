"""How slow is the database path from this machine? Times opening a connection apart from running a query.

    poetry run python -m scripts.db_latency                      # the DATABASE_URL of your .env (PgBouncer in development)
    poetry run python -m scripts.db_latency --url postgresql+psycopg://gamepicker:gamepicker@127.0.0.1:5432/gamepicker   # PostgreSQL directly, to compare

Why this exists: a load test showed a median of 50 ms next to a 95th percentile of 13 s, with no errors and fewer people than the connection pool holds.
That pattern means "a few requests are waiting for something that is not the pool",
and the first suspect is opening a NEW connection (TCP, login, and for PgBouncer a new server connection behind it).
A pooled application pays that once per connection and then reuses it, so the cost hides in the average and shows up as a tail while the pool warms up.
Three numbers separate the suspects:

- "new connection": connect, log in and run `SELECT 1`, on a fresh connection each time. Normal on one machine: a few to some tens of milliseconds.
- "query on a warm connection": a round trip only. Normal: 1-5 ms.
- "N new connections at the same time": wall-clock time for N people arriving together.
  If this is close to N times the single figure, connections are opened one after another (a proxy or a firewall in the path),
  which is how a pool warming up at 15 users becomes 15 seconds.

Only this machine is allowed as a target (the same rule as the load test), and nothing is written to the database.
"""

import argparse
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.db.session import connect_args_for
from scripts.load_test import require_local

#: A fresh connection slower than this (seconds, median) is the problem, not the application.
# Chosen well above a healthy loopback figure.
SLOW_CONNECTION = 0.25
#: A query on a warm connection slower than this is a slow network path, not slow SQL (the query is `SELECT 1`).
SLOW_ROUND_TRIP = 0.02
#: Concurrent opening counts as "one after another" when the wall time is at least this share of the sum of the single openings.
SERIALIZED_SHARE = 0.6


@dataclass(frozen=True)
class Result:
    new_connection: list[float]  # seconds, one per fresh connection (connect + SELECT 1 + close)
    warm_query: list[float]  # seconds, one per SELECT 1 on one open connection
    concurrent_count: int  # how many people arrived together
    concurrent_wall: float  # seconds for all of them to be connected and have run SELECT 1
    concurrent_each: list[float]  # seconds each of them needed


def _open_and_ping(engine) -> float:
    started = time.perf_counter()
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
    return time.perf_counter() - started


def measure(url: str, connections: int, queries: int, concurrent: int) -> Result:
    """Run the three measurements against `url`.
    A pool-less engine, so every connection is a real new one."""
    engine = create_engine(url, connect_args=connect_args_for(url), poolclass=NullPool)
    try:
        _open_and_ping(engine)  # not counted: the first connection also pays for importing the driver and resolving names
        fresh = [_open_and_ping(engine) for _ in range(connections)]

        warm = []
        with engine.connect() as connection:
            for _ in range(queries):
                started = time.perf_counter()
                connection.execute(text("SELECT 1"))
                warm.append(time.perf_counter() - started)

        started = time.perf_counter()
        with ThreadPoolExecutor(max_workers=concurrent) as pool:
            each = list(pool.map(lambda _: _open_and_ping(engine), range(concurrent)))
        wall = time.perf_counter() - started
    finally:
        engine.dispose()
    return Result(fresh, warm, concurrent, wall, each)


def _ms(seconds: float) -> str:
    return f"{seconds * 1000:.1f} ms"


def verdict(result: Result) -> list[str]:
    """The measurements as plain sentences, ending with what they point to.
    Pure, so the thresholds are testable."""
    median_new = statistics.median(result.new_connection)
    median_warm = statistics.median(result.warm_query)
    lines = [
        f"new connection (connect + log in + SELECT 1): median {_ms(median_new)}, slowest {_ms(max(result.new_connection))}  ({len(result.new_connection)} tries)",
        f"query on a warm connection:                    median {_ms(median_warm)}, slowest {_ms(max(result.warm_query))}  ({len(result.warm_query)} tries)",
        f"{result.concurrent_count} new connections at the same time:   {_ms(result.concurrent_wall)} for all, slowest single {_ms(max(result.concurrent_each))}",
        "",
    ]
    serialized = result.concurrent_count > 1 and result.concurrent_wall >= SERIALIZED_SHARE * sum(result.concurrent_each)
    if median_new >= SLOW_CONNECTION:
        lines.append(
            f"-> Opening a connection takes {_ms(median_new)}: that is the slowness. A pooled application pays it once per connection, so it shows as a few requests that wait seconds"
            " while the pool fills (the load test's tail), not as a slow median."
        )
        if serialized:
            lines.append("-> And they are opened one after another: people arriving together queue behind each other. Look at what sits between this program and the database (proxy, firewall, antivirus).")
    elif median_warm >= SLOW_ROUND_TRIP:
        lines.append(f"-> Every round trip costs {_ms(median_warm)}, with a warm connection: the path to the database is slow, and every request makes several round trips.")
    elif serialized and result.concurrent_wall >= SLOW_CONNECTION:
        lines.append("-> A single connection opens quickly, but several at once take as long as one after another: something in the path handles new connections one at a time.")
    else:
        lines.append("-> Connecting and querying are both fast here. The slowness of a load test is then not in the database path: look at the application (CPU) instead.")
    return lines


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scripts.db_latency", description="Time opening a database connection apart from running a query.")
    parser.add_argument("--url", help="database URL to test; default: DATABASE_URL of the settings (.env)")
    parser.add_argument("--connections", type=int, default=10, help="how many fresh connections to time, one after another (default 10)")
    parser.add_argument("--queries", type=int, default=30, help="how many SELECT 1 on one connection (default 30)")
    parser.add_argument("--concurrent", type=int, default=10, help="how many connections to open at the same time (default 10)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if min(args.connections, args.queries, args.concurrent) < 1:
        print("--connections, --queries and --concurrent must be at least 1", file=sys.stderr)
        return 2
    url = args.url
    if url is None:
        from app.config import settings

        url = settings.database_url
    require_local(url, "the database")
    shown = url.split("@")[-1] if "@" in url else url  # never print the password
    print(f"Timing the database path to {shown} ...")
    for line in verdict(measure(url, args.connections, args.queries, args.concurrent)):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())