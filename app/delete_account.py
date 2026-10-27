"""Delete one user and everything stored about them (the "delete my data" request of GDPR-style laws).

    poetry run python -m app.delete_account --account-id K7M2P-XQ4RT-9HWNB-3DFZC
    poetry run python -m app.delete_account --account-id k7m2p xq4rt 9hwnb 3dfzc --yes      # no confirmation prompt

The person identifies themselves with their *account ID* (app/account_id.py), never with a SteamID or a name, because those are public.
Run it from the project root, with the same `.env` (database and `USER_ID_ENCRYPTION_KEY`) and the same `MEDIA_DIR` as the app.
Use the direct database connection or PgBouncer, either works; it is a handful of statements.

What is removed: the user's row, their `user_games` rows and their wallpaper file.
The shared `games` table stays: it holds nothing personal.
Backups are not touched; the privacy policy has to say how long they are kept.

Order and re-running: the wallpaper file goes first, then the database rows in one transaction.
The wallpaper is derived data, and once the rows are gone the account ID can no longer lead to the file,
so deleting it last would leave an orphan that nothing could clean up.
Done this way, a failure at any point is fixed by running the same command again.

Exit codes: 0 deleted, 1 nothing deleted (unknown ID, declined, or the key cannot read the stored IDs), 2 a file or database error (run it again).
Nothing is written to the application log, and the ID is never echoed back; the terminal shows the SteamID so the operator can note what was erased.
"""

from __future__ import annotations

import argparse
import sys

from cryptography.fernet import InvalidToken
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import crud
from app.db.models import UserGame
from app.db.session import SessionLocal
from app.wallpaper.storage import wallpaper_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    # nargs="+": an ID pasted with spaces ("K7M2P XQ4RT ...") arrives as several words; they are joined again below.
    parser.add_argument("--account-id", nargs="+", required=True, metavar="ID", help="the account ID the person quoted")
    parser.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    args = parser.parse_args(argv)
    typed = " ".join(args.account_id)

    with SessionLocal() as db:
        try:
            steamid = crud.find_steamid_by_account_id(db, typed)
        except InvalidToken:
            print(
                "Stopped: a stored account ID cannot be read with the current USER_ID_ENCRYPTION_KEY. "
                "Is this the key the app runs with? Nothing was deleted.",
                file=sys.stderr,
            )
            return 1
        if steamid is None:
            print("No account has that ID. Nothing was deleted.", file=sys.stderr)
            return 1

        return _erase(db, steamid, assume_yes=args.yes)


def _erase(db: Session, steamid: str, *, assume_yes: bool) -> int:
    path = wallpaper_path(steamid)
    games = db.scalar(select(func.count()).select_from(UserGame).where(UserGame.steamid == steamid)) or 0
    print(f"Found SteamID {steamid}: {games} games, wallpaper {'present' if path.exists() else 'not generated'}.")
    if not assume_yes and input("Delete all of it for good? Type 'yes': ").strip().lower() != "yes":
        print("Cancelled. Nothing was deleted.")
        return 1

    try:
        path.unlink(missing_ok=True)
        crud.delete_user(db, steamid)
    except Exception as error:  # OSError for the file, SQLAlchemyError for the database; either way the remedy is to run it again
        print(f"Failed part-way ({type(error).__name__}: {error}). Run the same command again; it is safe to repeat.", file=sys.stderr)
        return 2

    print(f"Deleted SteamID {steamid}: the user, their {games} game records and their wallpaper.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
