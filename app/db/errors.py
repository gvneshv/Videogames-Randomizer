"""Which database errors mean "the database is not there right now", and how to say so in one log line.

Used by the 503 handler in `app/main.py` and by `/healthz`.

Why a handler and not the default 500: when PostgreSQL or PgBouncer is down, every request that touches the database raises the same error,
and the generic 500 path prints a full traceback (hundreds of lines of SQLAlchemy, psycopg and Starlette frames) for each one.
That drowns the one line that matters and tells the operator nothing the first line did not.
It is also the wrong answer for the visitor: "something went wrong" suggests a bug, while this is a passing outage that a retry fixes.

What counts (and what deliberately does not):
- `OperationalError`: the driver could not connect, or the server dropped the connection,
  or the server itself reports a transient condition (deadlock, serialization failure).
  All of them are "try again in a moment".
- `InterfaceError`: the connection object is unusable (a connection closed underneath us).
- `sqlalchemy.exc.TimeoutError`: the pool had no free connection within `DB_POOL_TIMEOUT_SECONDS`; the database is overloaded or unreachable, and the caller waited in vain.
Anything else (`IntegrityError`, `ProgrammingError`, `DataError`, ...) is OUR bug:
it keeps the 500 page and its traceback, because there the traceback is exactly what is needed.
"""

from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

# Classes, not a base class: SQLAlchemyError would also catch the bugs listed above.
DATABASE_UNAVAILABLE: tuple[type[Exception], ...] = (OperationalError, InterfaceError, PoolTimeoutError)

# A log line is for people; a driver message occasionally carries a long hint.
_MAX_LENGTH = 300


def describe(exc: BaseException) -> str:
    """One line for the log: the exception's class and the DRIVER's first message line, e.g.
    `OperationalError: connection failed: connection to server at "127.0.0.1", port 6432 failed: Connection refused`.

    It never uses `str(exc)` for errors that wrap a driver error: SQLAlchemy's text for those includes the SQL statement and its parameters,
    and the parameters are people's data (SteamIDs, game lists), which must not end up in a log.
    The driver's own message names the host and port, which is what the operator needs, and never the password.
    """
    inner = getattr(exc, "orig", None) or exc
    lines = str(inner).strip().splitlines()
    first = lines[0].strip() if lines else ""
    return f"{type(exc).__name__}: {first}"[:_MAX_LENGTH]