"""One-off copy of a development SQLite database into an (empty) PostgreSQL database.

    # 1. Create the tables in PostgreSQL with the migrations (the copy never creates or alters tables).
    poetry run alembic upgrade head
    # 2. Copy the rows.
    poetry run python scripts/copy_sqlite_to_postgres.py --source ./gamepicker.db --target postgresql+psycopg://gamepicker:gamepicker@127.0.0.1:5432/gamepicker

Use the direct PostgreSQL port, not PgBouncer's: this is a bulk administrative job, not request traffic.

What it does, and why it is built this way:
- Tables are reflected from both databases and copied in foreign-key order
  (users and games first, then the tables that point at them: user_games, user_sessions, folders, folder_games, wishlist_games), by *name* and *column name*,
  so it keeps working as the schema grows and it needs no app imports (it can be run from any working directory).
  A column that exists only on one side is reported and skipped instead of guessed at.
- It refuses to write into a table that already has rows.
  Re-running after a partial failure therefore cannot create duplicates;
  empty the target (or drop and recreate its schema) first.
- All inserts happen in ONE transaction: either everything arrives or nothing does.
- `alembic_version` is not copied: the target's own migration history is the truth about the target's schema.
- Afterwards row counts of every table are compared, and the script exits with an error if they differ.
- The `user_sessions` rows are copied, so a login cookie issued before the move keeps working afterwards.
- The source is opened read-only in effect: it only ever runs SELECTs.
- `folders.id` is a generated number.
  Rows are copied WITH their ids, which does not move PostgreSQL's counter for that column,
  so the first folder made afterwards would get id 1 again and collide with a copied one.
  After the inserts, in the same transaction, the counter of every table with a single integer key is set to the largest id copied
  (`reset_sequences`; a key that has no counter of its own, like `games.appid`, which Steam assigns, is simply left alone).
  If another table with a generated key is ever added, it is covered by that rule; a composite key never has one.
"""

import argparse
import os
import sys
from collections.abc import Sequence

from sqlalchemy import Connection, Integer, MetaData, Table, create_engine, func, insert, select, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import SQLAlchemyError

# Tables that belong to the migration tool, not to the application's data.
SKIPPED_TABLES = {"alembic_version"}
CHUNK_SIZE = 1000


def _reflect(engine: Engine) -> MetaData:
    metadata = MetaData()
    metadata.reflect(bind=engine)
    return metadata


def _row_count(engine: Engine, table: Table) -> int:
    with engine.connect() as conn:
        return conn.scalar(select(func.count()).select_from(table)) or 0


def reset_sequences(conn: Connection, tables: Sequence[Table]) -> list[str]:
    """Move PostgreSQL's id counter of each table with ONE integer primary key to just past the largest id stored; return the tables it touched.

    `pg_get_serial_sequence` answers NULL for a column with no counter of its own, and `setval(NULL, ...)` then does nothing,
    so a key that is not generated (`games.appid`) needs no special case here.
    An empty table keeps its counter at the start (`is_called` false), so the first id is 1.
    Does nothing on any other database: SQLite works the id out from the stored rows by itself.
    """
    if conn.dialect.name != "postgresql":
        return []
    quote = conn.dialect.identifier_preparer.quote
    touched = []
    for table in tables:
        key = list(table.primary_key.columns)
        if len(key) != 1 or not isinstance(key[0].type, Integer):
            continue
        name, column = quote(table.name), quote(key[0].name)
        conn.execute(
            text(
                f"SELECT setval(pg_get_serial_sequence(:table, :column), COALESCE((SELECT MAX({column}) FROM {name}), 1), (SELECT MAX({column}) IS NOT NULL FROM {name}))"
            ),
            {"table": table.name, "column": key[0].name},
        )
        touched.append(table.name)
    return touched


def copy_database(source: Engine, target: Engine) -> dict[str, int]:
    """Copy every application table from `source` to `target`; return {table name: rows copied}.

    Raises RuntimeError before writing anything if the target lacks a table, or has rows in a table that would be written to.
    """
    source_meta, target_meta = _reflect(source), _reflect(target)

    # Parents before children, so the foreign keys are satisfied as rows arrive.
    # Ordered by the TARGET's keys: that is the schema being filled.
    plan: list[tuple[Table, Table]] = []
    for target_table in target_meta.sorted_tables:
        if target_table.name in SKIPPED_TABLES:
            continue
        source_table = source_meta.tables.get(target_table.name)
        if source_table is None:
            print(f"note: the source has no table {target_table.name!r}; nothing to copy for it")
            continue
        plan.append((source_table, target_table))
    unknown = sorted(set(source_meta.tables) - set(target_meta.tables) - SKIPPED_TABLES)
    if unknown:
        raise RuntimeError(f"The source has tables the target lacks: {unknown}. Run `alembic upgrade head` on the target first.")

    for _, target_table in plan:
        existing = _row_count(target, target_table)
        if existing:
            raise RuntimeError(f"Target table {target_table.name!r} already has {existing} rows; refusing to copy into it.")

    copied: dict[str, int] = {}
    with target.begin() as out:  # one transaction: all or nothing
        for source_table, target_table in plan:
            columns = [c.name for c in target_table.columns if c.name in source_table.columns]
            skipped = sorted(set(source_table.columns.keys()) - set(columns))
            if skipped:
                print(f"note: {source_table.name}: source columns not in the target, skipped: {skipped}")
            missing = [c.name for c in target_table.columns if c.name not in columns and not c.nullable and c.server_default is None]
            if missing:
                raise RuntimeError(f"{target_table.name}: required target columns missing in the source: {missing}")

            total = 0
            with source.connect() as src:
                result = src.execute(select(*[source_table.c[name] for name in columns])).mappings()
                while chunk := result.fetchmany(CHUNK_SIZE):
                    out.execute(insert(target_table), [dict(row) for row in chunk])
                    total += len(chunk)
            copied[target_table.name] = total
        reset_sequences(out, [target_table for _, target_table in plan])

    # Verified after the commit, from fresh connections, so it reflects what is really stored.
    mismatches = [
        f"{name}: source {_row_count(source, source_meta.tables[name])}, target {_row_count(target, target_meta.tables[name])}"
        for name in copied
        if _row_count(source, source_meta.tables[name]) != _row_count(target, target_meta.tables[name])
    ]
    if mismatches:
        raise RuntimeError("Row counts differ after the copy: " + "; ".join(mismatches))
    return copied


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--source", required=True, help="SQLite file path (./gamepicker.db) or a full SQLAlchemy URL")
    parser.add_argument("--target", required=True, help="PostgreSQL URL, e.g. postgresql+psycopg://user:password@127.0.0.1:5432/gamepicker")
    args = parser.parse_args(argv)

    source_url = args.source if "://" in args.source else f"sqlite:///{args.source}"
    if make_url(args.target).get_backend_name() != "postgresql":
        parser.error("--target must be a PostgreSQL URL")
    if make_url(source_url).get_backend_name() == "sqlite":
        path = make_url(source_url).database
        if not path or path == ":memory:":
            parser.error("--source must point to an existing SQLite file")
        if not os.path.exists(path):
            parser.error(f"SQLite file not found: {path}")  # SQLAlchemy would silently create an empty one

    source, target = create_engine(source_url), create_engine(args.target, connect_args={"prepare_threshold": None})
    try:
        copied = copy_database(source, target)
    except RuntimeError as problem:
        print(f"error: {problem}", file=sys.stderr)
        return 1
    except SQLAlchemyError as problem:
        # Typically "connection refused" (is `docker compose up -d` running?) or a wrong password.
        # The first line of the driver's message is the useful part; the traceback is not, and it could contain the connection URL.
        print(f"error: database problem: {str(problem).splitlines()[0]}", file=sys.stderr)
        return 1
    finally:
        source.dispose()
        target.dispose()
    for name, count in copied.items():
        print(f"{name:12} {count:8} rows copied")
    print("done: row counts match in every table")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
