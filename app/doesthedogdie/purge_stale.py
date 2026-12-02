"""Delete the stored DoesTheDogDie counts that are older than their terms let us keep.

    poetry run python -m app.doesthedogdie.purge_stale                 # DRY RUN: only says how many games' counts are stale
    poetry run python -m app.doesthedogdie.purge_stale --execute       # really deletes them

Their free tier asks that what we store from them is refreshed at least every 30 days (docs/ARCHITECTURE.md, section 9).
The card already ignores a copy older than that (`logic.FLAGS_MAX_AGE_DAYS`) and fetches again when pressed;
this command removes the old rows for good, so nothing outlives the limit just because nobody pressed the button.
Run it daily from cron (docker/ops has the other scheduled commands).
It is safe to repeat.

Exit codes: 0 done (or a dry run), 1 a bad option, 2 a database error.
Nothing is written to the application log.
"""

from __future__ import annotations

import argparse
import datetime
import sys

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db import crud
from app.db.session import SessionLocal
from app.doesthedogdie import logic


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.doesthedogdie.purge_stale", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--days", type=int, default=logic.FLAGS_MAX_AGE_DAYS, help=f"older than this many days (default {logic.FLAGS_MAX_AGE_DAYS}, their limit; a larger value is refused when deleting)")
    parser.add_argument("--execute", action="store_true", help="really delete (without it, nothing is changed)")
    return parser


def run(db: Session, args: argparse.Namespace, now: datetime.datetime) -> int:
    cutoff = now - datetime.timedelta(days=args.days)
    games = crud.count_stale_content_flags(db, cutoff)
    print(f"Games whose DoesTheDogDie counts were fetched before {cutoff:%Y-%m-%d} ({args.days} days ago): {games}.")
    if not args.execute:
        print("Dry run: nothing was deleted. To delete, add --execute.")
        return 0
    try:
        rows = crud.delete_stale_content_flags(db, cutoff)
    except SQLAlchemyError as error:
        print(f"Failed ({type(error).__name__}). Run the same command again; it is safe to repeat.", file=sys.stderr)
        return 2
    print(f"Deleted {rows} row(s) of {games} game(s).")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.days < 1:
        print("--days must be at least 1.", file=sys.stderr)
        return 1
    if args.execute and args.days > logic.FLAGS_MAX_AGE_DAYS:
        print(f"Refused: deleting with --days above {logic.FLAGS_MAX_AGE_DAYS} would keep data longer than their terms allow.", file=sys.stderr)
        return 1
    with SessionLocal() as db:
        return run(db, args, crud.utcnow())


if __name__ == "__main__":
    raise SystemExit(main())
