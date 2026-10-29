"""Write a copy of everything held about one person to a ZIP file (their "give me my data" request).

    poetry run python -m app.export_account --account-id K7M2P-XQ4RT-9HWNB-3DFZC
    poetry run python -m app.export_account --account-id k7m2p xq4rt 9hwnb 3dfzc --out /secure/place/copy.zip

The person identifies themselves with their *account ID* (app/account_id.py), never with a SteamID or a name, because those are public.
Run it from the project root, with the same `.env` (database and `USER_ID_ENCRYPTION_KEY`) and the same `MEDIA_DIR` as the app.
What the ZIP contains is described in app/data_export.py.

The file contains the person's account ID and their whole library, so it is treated like the secret it is:
- the default name has the date and time and nothing about the person (never their SteamID or ID);
- it is created readable by the current user only (mode 600 on Linux), and an existing file is never overwritten;
- the command prints where it wrote the file, never the ID.
Send it the way you would send a password: not as a plain attachment to a message that also names the account, and delete your copy once it has been delivered.
Nothing is changed in the database and nothing is written to the application log.

Exit codes: 0 written, 1 nothing written (unknown ID, or the key cannot read the stored IDs), 2 the file could not be written.
"""

from __future__ import annotations

import argparse
import datetime
import os
import sys
from pathlib import Path

from app import data_export
from app.cli_support import find_steamid_or_report
from app.db.session import SessionLocal
from app.wallpaper.storage import wallpaper_path


def _default_name() -> Path:
    return Path(f"account-export-{datetime.datetime.now(datetime.timezone.utc):%Y%m%d-%H%M%S}.zip")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    # nargs="+": an ID pasted with spaces ("K7M2P XQ4RT ...") arrives as several words; they are joined again below.
    parser.add_argument("--account-id", nargs="+", required=True, metavar="ID", help="the account ID the person quoted")
    parser.add_argument("--out", type=Path, default=None, help="where to write the ZIP (default: account-export-<date>-<time>.zip in the current folder)")
    args = parser.parse_args(argv)
    typed = " ".join(args.account_id)
    out: Path = args.out or _default_name()

    with SessionLocal() as db:
        steamid = find_steamid_or_report(db, typed, nothing_done="Nothing was exported.")
        if steamid is None:
            return 1
        data = data_export.collect(db, steamid)
    if data is None:  # deleted between the lookup and now
        print("The account no longer exists. Nothing was exported.", file=sys.stderr)
        return 1

    try:
        wallpaper = wallpaper_path(steamid)
        payload = data_export.build_zip(data, wallpaper.read_bytes() if data["files"]["wallpaper"] else None)
        # "xb": fail if the file exists instead of overwriting someone's earlier copy; 0o600: readable by this user only.
        descriptor = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
    except OSError as error:
        print(f"Could not write the file ({type(error).__name__}: {error}). Nothing was exported.", file=sys.stderr)
        return 2

    print(f"Wrote {out} ({len(data['games'])} games, wallpaper {'included' if data['files']['wallpaper'] else 'not generated'}).")
    print("It contains the account ID and the whole library: send it securely and delete your copy afterwards.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
