"""Delete stored DoesTheDogDie counts: the ones older than their terms let us keep, or (on purpose) those of one game or of all games.

    poetry run python -m app.doesthedogdie.purge_stale                 # DRY RUN: only says how many games' counts are stale
    poetry run python -m app.doesthedogdie.purge_stale --execute       # really deletes them
    poetry run python -m app.doesthedogdie.purge_stale --appid 1086940 --execute   # forget one game now, e.g. to fetch it again after the matching logic changed
    poetry run python -m app.doesthedogdie.purge_stale --all --execute             # forget every game

Their free tier asks that what we store from them is refreshed at least every 30 days (docs/ARCHITECTURE.md, section 9).
The card already ignores a copy older than that (`logic.FLAGS_MAX_AGE_DAYS`) and fetches again when pressed;
this command removes the old rows for good, so nothing outlives the limit just because nobody pressed the button.
Run it daily from cron (docker/ops has the other scheduled commands).
It is safe to repeat.
`--appid` and `--all` ignore age: they are for correcting data (a game fetched with older matching rules) and only make the next press of the button ask them again,
which costs requests from their free tier; deleting early never breaks their terms, only keeping late does.
Without `--execute` they are a dry run too.

Exit codes: 0 done (or a dry run), 1 a bad option value, 2 a database error (argparse's own usage errors, such as combining --all with --appid, also exit 2).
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
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--appid", type=int, help="instead of by age, delete the counts of this one game (Steam appid)")
    scope.add_argument("--all", action="store_true", help="instead of by age, delete the counts of every game")
    parser.add_argument("--execute", action="store_true", help="really delete (without it, nothing is changed)")
    return parser


def run(db: Session, args: argparse.Namespace, now: datetime.datetime) -> int:
    by_choice = args.all or args.appid is not None
    cutoff = now - datetime.timedelta(days=args.days)
    if by_choice:
        games = crud.count_content_flag_games(db, args.appid)
        print(f"Games with stored DoesTheDogDie counts{f' (appid {args.appid})' if args.appid is not None else ''}: {games}.")
    else:
        games = crud.count_stale_content_flags(db, cutoff)
        print(f"Games whose DoesTheDogDie counts were fetched before {cutoff:%Y-%m-%d} ({args.days} days ago): {games}.")
    if not args.execute:
        print("Dry run: nothing was deleted. To delete, add --execute.")
        return 0
    try:
        rows = crud.delete_content_flags(db, args.appid) if by_choice else crud.delete_stale_content_flags(db, cutoff)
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
