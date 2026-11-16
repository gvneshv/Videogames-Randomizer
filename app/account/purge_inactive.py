"""Delete the accounts nobody has used for a year (the "inactive accounts" promise of the privacy policy, section 7).

    poetry run python -m app.account.purge_inactive                                   # DRY RUN: only says what would be deleted
    poetry run python -m app.account.purge_inactive --days 180                         # dry run with a shorter period, to see the effect of a change
    poetry run python -m app.account.purge_inactive --execute --notice-published 2026-12-01     # really deletes

An account's age is `users.last_seen`: the last day it was used while signed in (written at most once a day, see crud.touch_last_seen).
Existing accounts were given the date of the migration that added the column, so nobody can be purged before a full period has passed since then.

Three guards keep a slip from becoming a mass deletion; each refuses with exit code 1 and deletes nothing:

1. **It is a dry run unless you say `--execute`.**
   The default output is the list of what would go, so reading it is always safe.
2. **`--execute` needs `--notice-published YYYY-MM-DD`**:
   the day the start of automatic deletion was announced in the privacy policy (section 7), which promises at least 30 days.
   The date must be at least that long ago.
   The command cannot check that you really published it; it makes you state it, and makes "I forgot" impossible.
3. **`--execute` accepts only a period of 365 days or more.** `--days` below that works for a dry run (to preview), never for deleting.

What is removed for each account is exactly what `python -m app.account.delete` removes: the wallpaper file, then the user and their game rows in one transaction.
Backups are not touched (the policy gives how long they keep deleted data).
Before each deletion the account is checked again, so someone who came back after the list was made is left alone.
At most `--limit` accounts (default 500) are deleted per run, to bound the damage of anything unforeseen; run it again for more.

Accounts with no `last_seen` at all are never deleted, only counted: "unknown" is not "inactive" (see User.last_seen).

Exit codes: 0 done (or a dry run), 1 refused by a guard (or a bad option), 2 a file or database error part-way (run the same command again; it is safe to repeat).
Run it from the project root with the app's `.env` and `MEDIA_DIR`, like the other commands in this folder.
Nothing is written to the application log.
"""

from __future__ import annotations

import argparse
import datetime
import sys

from sqlalchemy.orm import Session

from app.db import crud
from app.db.session import SessionLocal
from app.wallpaper.storage import wallpaper_path

#: How long an account may go unused before it is deleted.
# The privacy policy states the same figure; tests/api/test_legal.py keeps the two together.
INACTIVE_AFTER_DAYS = 365
#: The least notice the privacy policy promises before automatic deletion starts.
NOTICE_DAYS = 30
#: How many accounts one run may delete.
DEFAULT_LIMIT = 500
#: How many accounts a dry run lists by name before it only counts.
PREVIEW_ROWS = 20


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.account.purge_inactive", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--days", type=int, default=INACTIVE_AFTER_DAYS, help=f"unused for this many days (default {INACTIVE_AFTER_DAYS}; below that only a dry run is allowed)")
    parser.add_argument("--execute", action="store_true", help="really delete (without it, nothing is changed)")
    parser.add_argument("--notice-published", metavar="YYYY-MM-DD", help=f"the day the start of automatic deletion was announced; needed with --execute, at least {NOTICE_DAYS} days ago")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help=f"delete at most this many accounts in one run (default {DEFAULT_LIMIT})")
    return parser


def check_guards(args: argparse.Namespace, today: datetime.date) -> str | None:
    """Why this run must not delete anything, or None if it may.
    Pure, so every guard is testable without a database."""
    if args.days < 1 or args.limit < 1:
        return "--days and --limit must be at least 1."
    if not args.execute:
        return None
    if args.days < INACTIVE_AFTER_DAYS:
        return f"Refused: deleting needs a period of at least {INACTIVE_AFTER_DAYS} days (the policy says so). --days below that is only for a dry run."
    if not args.notice_published:
        return f"Refused: --execute needs --notice-published YYYY-MM-DD, the day the start of automatic deletion was announced (at least {NOTICE_DAYS} days ago)."
    try:
        published = datetime.date.fromisoformat(args.notice_published)
    except ValueError:
        return f"Refused: --notice-published {args.notice_published!r} is not a date like 2026-12-01."
    earliest = published + datetime.timedelta(days=NOTICE_DAYS)
    if earliest > today:
        return f"Refused: a notice published on {published} allows deleting from {earliest}; today is {today}."
    return None


def run(db: Session, args: argparse.Namespace, now: datetime.datetime) -> int:
    cutoff = now - datetime.timedelta(days=args.days)
    total = crud.count_inactive_users(db, cutoff)
    unmeasured = crud.count_unmeasured_users(db)
    batch = crud.find_inactive_users(db, cutoff, args.limit if args.execute else PREVIEW_ROWS)
    print(f"Accounts last seen before {cutoff:%Y-%m-%d} ({args.days} days ago): {total}.")
    if unmeasured:
        print(f"{unmeasured} account(s) have no last-seen date and are never deleted by this command (they get one at their next visit).")

    if not args.execute:
        for steamid, seen in batch:
            print(f"  {steamid}  last seen {seen:%Y-%m-%d}")
        if total > len(batch):
            print(f"  ... and {total - len(batch)} more.")
        print("Dry run: nothing was deleted. To delete, add --execute and --notice-published YYYY-MM-DD.")
        return 0

    deleted = 0
    for steamid, seen in batch:
        try:
            # Re-check first, then the wallpaper, then the rows: the same order and reasons as app/account/delete.py (the file must go while the account still leads to it).
            if not _still_inactive(db, steamid, cutoff):
                print(f"  {steamid}: came back since the list was made, left alone.")
                continue
            wallpaper_path(steamid).unlink(missing_ok=True)
            if crud.delete_user_if_inactive(db, steamid, cutoff) is None:
                print(f"  {steamid}: came back just now, left alone (its wallpaper will be generated again).")
                continue
        except Exception as error:  # OSError for the file, SQLAlchemyError for the database; either way the remedy is to run it again
            print(f"Failed part-way at {steamid} after {deleted} deletion(s) ({type(error).__name__}: {error}). Run the same command again; it is safe to repeat.", file=sys.stderr)
            return 2
        deleted += 1
        print(f"  deleted {steamid} (last seen {seen:%Y-%m-%d})")
    print(f"Deleted {deleted} account(s)." + (f" {total - len(batch)} more are waiting: run it again." if total > len(batch) else ""))
    return 0


def _still_inactive(db: Session, steamid: str, cutoff: datetime.datetime) -> bool:
    """Read-only re-check, done BEFORE the wallpaper file is removed (see `run`)."""
    last_seen = crud.get_last_seen(db, steamid)
    db.rollback()
    return last_seen is not None and last_seen < cutoff


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    now = crud.utcnow()
    problem = check_guards(args, now.date())
    if problem:
        print(problem, file=sys.stderr)
        return 1
    with SessionLocal() as db:
        return run(db, args, now)


if __name__ == "__main__":
    raise SystemExit(main())