"""Delete one person's generated wallpaper and nothing else (the account, the library and their choices stay).

    poetry run python -m app.wallpaper.delete                       # asks for the account ID
    poetry run python -m app.wallpaper.delete --account-id K7M2P-XQ4RT-9HWNB-3DFZC --yes

For a request such as "remove my wallpaper, but keep my account", or when the person withdraws the consent the wallpaper feature asks for.
The person identifies themselves with their *account ID*, never a SteamID or a name.
Run it from the project root with the app's `.env` and the same `MEDIA_DIR`.
The wallpaper is derived data: the person can generate a new one at any time.
Backups are not touched.

Exit codes: 0 done (also when there was no wallpaper: the wanted state is reached), 1 nothing done (unknown ID, no ID, declined, or the key cannot read the stored IDs),
2 the file could not be deleted (run it again).
"""

from __future__ import annotations

import argparse
import sys

from app.account.cli_support import find_steamid_or_report, get_account_id
from app.db.session import SessionLocal
from app.wallpaper.storage import wallpaper_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--account-id", nargs="+", default=None, metavar="ID", help="the account ID the person quoted (asked for when left out)")
    parser.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    args = parser.parse_args(argv)

    typed = get_account_id(args.account_id, nothing_done="Nothing was deleted.")
    if typed is None:
        return 1
    with SessionLocal() as db:
        steamid = find_steamid_or_report(db, typed, nothing_done="Nothing was deleted.")
    if steamid is None:
        return 1

    path = wallpaper_path(steamid)
    if not path.exists():
        print(f"SteamID {steamid} has no wallpaper. Nothing to delete.")
        return 0
    if not args.yes and input(f"Delete the wallpaper of SteamID {steamid}? Type 'yes': ").strip().lower() != "yes":
        print("Cancelled. Nothing was deleted.")
        return 1
    try:
        path.unlink(missing_ok=True)
    except OSError as error:
        print(f"Could not delete the file ({type(error).__name__}: {error}). Run the same command again.", file=sys.stderr)
        return 2
    print(f"Deleted the wallpaper of SteamID {steamid}. The account and library are untouched.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
