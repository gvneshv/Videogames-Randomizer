"""Create an empty scratch database next to a PostgreSQL database and print its URL.

    python scripts/reset_scratch_database.py postgresql+psycopg://gamepicker:gamepicker@localhost:5432/gamepicker
    -> postgresql+psycopg://gamepicker:***@localhost:5432/gamepicker_check   (the real password is printed, see below)

`scripts/check.ps1` uses it to run `alembic upgrade head` and `alembic check` on a database nobody cares about,
so a broken migration can never leave the development database half-migrated.
The scratch database is called `<name>_check`; it is dropped (even if something is still connected) and created again on every call.
The name is derived, never taken from the argument, so the database you pass in is only used to log in and is never touched.

Deliberately independent of the app (no `app.*` imports, no settings): it must work before the app is configured and from any working directory.
The printed URL contains the password, because the caller needs it to connect; do not paste this output into a bug report.
"""

import sys

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url


def reset_scratch_database(url_text: str) -> str:
    url = make_url(url_text)
    if url.get_backend_name() != "postgresql":
        raise SystemExit(f"Expected a PostgreSQL URL, got {url.get_backend_name()!r}")
    name = f"{url.database or 'postgres'}_check"
    # CREATE/DROP DATABASE refuse to run inside a transaction, hence AUTOCOMMIT, and they have to be issued from a *different* database.
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            quoted = admin.dialect.identifier_preparer.quote(name)
            # WITH (FORCE) disconnects leftover sessions (PostgreSQL 13+) so a crashed earlier run cannot block this one.
            conn.exec_driver_sql(f"DROP DATABASE IF EXISTS {quoted} WITH (FORCE)")
            conn.exec_driver_sql(f"CREATE DATABASE {quoted}")
    finally:
        admin.dispose()
    return url.set(database=name).render_as_string(hide_password=False)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(reset_scratch_database(sys.argv[1]))