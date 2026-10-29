"""What the operator commands (`python -m app.delete_account`, `python -m app.export_account`) have in common: finding the user by the account ID they were given."""

from __future__ import annotations

import sys

from cryptography.fernet import InvalidToken
from sqlalchemy.orm import Session

from app.db import crud


def find_steamid_or_report(db: Session, typed_id: str, *, nothing_done: str) -> str | None:
    """The SteamID of the account that has this ID, or None after telling the operator why not (on stderr).

    `nothing_done` finishes both messages ("Nothing was deleted.", "Nothing was exported."), so the operator reads that the command stopped before it did anything.
    An unreadable stored ID (the key is not the one the data was written with) is reported as that, not as "no such account":
    with a wrong key *every* ID looks unknown, and telling someone their account does not exist would be a wrong answer.
    """
    try:
        steamid = crud.find_steamid_by_account_id(db, typed_id)
    except InvalidToken:
        print(
            f"Stopped: a stored account ID cannot be read with the current USER_ID_ENCRYPTION_KEY. Is this the key the app runs with? {nothing_done}",
            file=sys.stderr,
        )
        return None
    if steamid is None:
        print(f"No account has that ID. {nothing_done}", file=sys.stderr)
    return steamid
