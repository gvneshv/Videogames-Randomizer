"""Write a copy of everything held about one person to a ZIP file, or e-mail it to them (their "give me my data" request).

    poetry run python -m app.account.export                      # asks for the account ID, then for an e-mail address (empty = just save the file)
    poetry run python -m app.account.export --account-id K7M2P-XQ4RT-9HWNB-3DFZC
    poetry run python -m app.account.export --account-id k7m2p xq4rt 9hwnb 3dfzc --email person@example.com
    poetry run python -m app.account.export --account-id ... --out /secure/place/copy.zip

The person identifies themselves with their *account ID* (app/account/account_id.py), never with a SteamID or a name, because those are public.
Run it from the project root, with the same `.env` (database and `USER_ID_ENCRYPTION_KEY`) and the same `MEDIA_DIR` as the app.
What the ZIP contains is described in app/account/data_export.py.

Without `--account-id` the command asks for it (so it stays out of the shell history) and then also asks for an e-mail address.
With `--account-id` it asks nothing, so it can be scripted; add `--email` to send.

Where the copy goes:
- default: `<EXPORT_DIR>/<steamid>.zip` (a SteamID is unique, so the name is too).
  A newer copy for the same person replaces the older one.
  `python -m app.account.cleanup_exports` deletes copies older than EXPORT_RETENTION_DAYS (7), so nothing lingers if you forget.
- `--out PATH`: exactly there; an existing file is not overwritten.
- `--email ADDRESS`: sent as an attachment and NOT written to disk at all, so there is nothing to clean up.
  If sending fails, nothing was kept: run it again, or run it without `--email` to get the file.
  Needs the SMTP_* settings (.env.example).
  Check that the address is the one the person gave you; we hold no e-mail addresses and cannot verify it.

The ZIP holds the account ID and the whole library, so files are created readable by the current user only (mode 600 on Linux; the folder 700).
The command prints where it wrote the file or who it was sent to, never the ID.
Nothing is changed in the database and nothing is written to the application log.

Exit codes: 0 done, 1 nothing done (unknown ID, no ID typed, bad address, mail not set up, or the key cannot read the stored IDs), 2 the file could not be written,
3 the mail server refused the message.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from app import mailer
from app.account import data_export
from app.account.cli_support import find_steamid_or_report, get_account_id
from app.config import settings
from app.db.session import SessionLocal
from app.wallpaper.storage import wallpaper_path

_MAIL_BODY = """Hello,

You asked {site} for a copy of the data it holds about you.
It is attached as a ZIP file; README.txt inside explains every field, games.csv opens in Excel and account.json is the same data for programs.

The file contains your account ID and your game library.
Please keep it private, and delete this message when you no longer need it.
If you did not ask for this, ignore this message{contact}.
"""


def _write_new(path: Path, payload: bytes) -> None:
    """Create `path` for this user only; fail if it exists (the `--out` rule: never overwrite somebody's file)."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(payload)


def _write_replacing(path: Path, payload: bytes) -> None:
    """Write the default copy: into a hidden temporary file first, then rename over the old copy, so a half-written file is never left under the real name."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.unlink(missing_ok=True)  # a leftover of a crashed run
    try:
        _write_new(temporary, payload)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    # nargs="+": an ID pasted with spaces ("K7M2P XQ4RT ...") arrives as several words; they are joined again in get_account_id.
    parser.add_argument("--account-id", nargs="+", default=None, metavar="ID", help="the account ID the person quoted (asked for when left out)")
    parser.add_argument("--email", default=None, metavar="ADDRESS", help="send the copy to this address instead of saving a file")
    parser.add_argument("--out", type=Path, default=None, help="write the ZIP exactly here instead of <EXPORT_DIR>/<steamid>.zip")
    args = parser.parse_args(argv)
    if args.email and args.out:
        parser.error("--email and --out cannot be combined: a mailed copy is not kept on disk")

    interactive = args.account_id is None
    typed = get_account_id(args.account_id, nothing_done="Nothing was exported.")
    if typed is None:
        return 1
    email: str | None = args.email
    if interactive and email is None and not args.out:
        email = input("E-mail address to send it to (empty = just save the file): ").strip() or None

    # Everything that can be known to be wrong without touching the data is checked first, so a typo costs nothing.
    if email:
        if not mailer.is_valid_address(email):
            print("That does not look like an e-mail address. Nothing was exported.", file=sys.stderr)
            return 1
        problem = mailer.configuration_problem()
        if problem:
            print(f"{problem} Nothing was exported.", file=sys.stderr)
            return 1

    with SessionLocal() as db:
        steamid = find_steamid_or_report(db, typed, nothing_done="Nothing was exported.")
        if steamid is None:
            return 1
        data = data_export.collect(db, steamid)
    if data is None:  # deleted between the lookup and now
        print("The account no longer exists. Nothing was exported.", file=sys.stderr)
        return 1

    summary = f"{len(data['games'])} games, wallpaper {'included' if data['files']['wallpaper'] else 'not generated'}"
    try:
        wallpaper = wallpaper_path(steamid)
        payload = data_export.build_zip(data, wallpaper.read_bytes() if data["files"]["wallpaper"] else None)
        filename = data_export.export_filename(steamid)
        if email:
            contact = f" or write to {settings.contact_email}" if settings.contact_email else ""
            body = _MAIL_BODY.format(site=settings.site_name, contact=contact)
            try:
                mailer.send_with_attachment(email, f"Your data from {settings.site_name}", body, filename, payload)
            except mailer.MailError as error:
                print(f"{error} Nothing was kept on disk; run the command again, or without --email to save the file.", file=sys.stderr)
                return 3
            print(f"Sent to {email} ({summary}). No file was kept.")
            return 0
        if args.out:
            _write_new(args.out, payload)
            where = args.out
        else:
            where = Path(settings.export_dir) / filename
            _write_replacing(where, payload)
    except OSError as error:
        print(f"Could not write the file ({type(error).__name__}: {error}). Nothing was exported.", file=sys.stderr)
        return 2

    print(f"Wrote {where} ({summary}).")
    print("It contains the account ID and the whole library: send it securely, and delete it once delivered (or let `python -m app.account.cleanup_exports` do it).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
