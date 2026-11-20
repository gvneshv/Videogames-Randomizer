"""Show who an account ID belongs to and which games it holds, so the operator can compare it with what the requester says (read-only).

    poetry run python -m app.account.show                       # asks for the account ID
    poetry run python -m app.account.show --account-id K7M2P-XQ4RT-9HWNB-3DFZC
    poetry run python -m app.account.show --account-id ... --no-games

Use it when a request needs a sanity check ("my library has these games", "my Steam name is ..."): the ID proves ownership, the rest lets you compare details.
Shown: SteamID, Steam display name, when the account was created and the library last fetched, and the whole library (game names and Steam app numbers).
NOT shown: the account ID (you typed it), the person's choices (which games are in the pool, which are completed), wallpaper, custom folders or the wishlist.
Nothing is changed, written to the application log or kept.
The output is personal data: do not paste it into tickets or chats.

Exit codes: 0 shown, 1 nothing shown (unknown ID, no ID, or the key cannot read the stored IDs).
"""

from __future__ import annotations

import argparse

from app.account import data_export
from app.account.cli_support import find_steamid_or_report, get_account_id
from app.db.session import SessionLocal


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--account-id", nargs="+", default=None, metavar="ID", help="the account ID the person quoted (asked for when left out)")
    parser.add_argument("--no-games", action="store_true", help="show the account details only, not the library")
    args = parser.parse_args(argv)

    typed = get_account_id(args.account_id, nothing_done="Nothing was shown.")
    if typed is None:
        return 1
    with SessionLocal() as db:
        steamid = find_steamid_or_report(db, typed, nothing_done="Nothing was shown.")
        if steamid is None:
            return 1
        data = data_export.collect(db, steamid)
    if data is None:  # deleted between the lookup and now
        print("The account no longer exists. Nothing was shown.")
        return 1

    account, games = data["account"], data["games"]
    print(f"SteamID:               {account['steam_id']}")
    print(f"Steam display name:    {account['steam_display_name'] or '(not recorded)'}")
    print(f"Account created:       {account['account_created_at'] or '(unknown)'}")
    print(f"Library last fetched:  {account['library_last_fetched_at'] or '(never)'}")
    print(f"Last seen:             {account['last_seen_at'] or '(not recorded)'}")
    print(f"Games in the library:  {len(games)}")
    if not args.no_games:
        for game in games:  # already sorted by name, ignoring case
            print(f"  {game['steam_app_id']:>9}  {game['name']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
