"""Delete the copies of people's data that `python -m app.account.export` left in EXPORT_DIR once they are old enough.

    poetry run python -m app.account.cleanup_exports                # older than EXPORT_RETENTION_DAYS (7)
    poetry run python -m app.account.cleanup_exports --days 1
    poetry run python -m app.account.cleanup_exports --dry-run      # only list what would go

Those files hold an account ID and a whole library, so they must not pile up. Run this daily (cron, Task Scheduler or a compose job); it is safe to run at any time.

What it will and will not touch: only regular files directly inside EXPORT_DIR whose names are exactly `<17 digits>.zip` (or the hidden `.tmp` of a copy being written),
older than the limit by modification time.
No sub-folders, no symlinks, nothing else, so a wrongly set EXPORT_DIR cannot make it delete anything but our own files.
Copies written with `--out` somewhere else are the operator's responsibility.

Exit codes: 0 done (also when there is nothing to delete or the folder does not exist), 2 some file could not be deleted (the rest were; run it again).
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from app.config import settings
from app.account.data_export import EXPORT_FILE_RE

_DAY_SECONDS = 24 * 60 * 60


def old_exports(directory: Path, days: float, now: float | None = None) -> list[Path]:
    """The copies in `directory` last modified more than `days` days before `now`."""
    cutoff = (time.time() if now is None else now) - days * _DAY_SECONDS
    found = []
    for entry in sorted(directory.iterdir()):
        if not EXPORT_FILE_RE.fullmatch(entry.name) or entry.is_symlink() or not entry.is_file():
            continue
        if entry.stat().st_mtime < cutoff:
            found.append(entry)
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--days", type=float, default=None, help=f"delete copies older than this many days (default: EXPORT_RETENTION_DAYS, now {settings.export_retention_days})")
    parser.add_argument("--dry-run", action="store_true", help="only list what would be deleted")
    args = parser.parse_args(argv)
    days = settings.export_retention_days if args.days is None else args.days
    if days < 0:
        parser.error("--days cannot be negative")

    directory = Path(settings.export_dir)
    if not directory.is_dir():
        print(f"{directory} does not exist: nothing to clean.")
        return 0

    old = old_exports(directory, days)
    removed = failed = 0
    for path in old:
        if args.dry_run:
            print(f"Would delete {path.name}")
            continue
        try:
            path.unlink()
            removed += 1
            print(f"Deleted {path.name}")
        except OSError as error:
            failed += 1
            print(f"Could not delete {path.name} ({type(error).__name__}: {error}).", file=sys.stderr)

    count = len(old) if args.dry_run else removed
    print(f"{count} {'copy' if count == 1 else 'copies'} {'would be deleted' if args.dry_run else 'deleted'} (older than {days:g} days).")
    return 2 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
