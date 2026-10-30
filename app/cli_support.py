"""What the operator commands (`python -m app.delete_account`, `export_account`, `delete_wallpaper`, `show_account`) have in common:
getting the account ID and finding the user by it."""

from __future__ import annotations

import sys
from collections.abc import Sequence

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


def get_account_id(given: Sequence[str] | None, *, nothing_done: str) -> str | None:
    """The account ID the operator was given: from `--account-id`, or else asked for on the terminal (so it never has to appear in the shell history).

    `--account-id` takes several words because an ID pasted with spaces ("K7M2P XQ4RT ...") arrives split; they are joined again here.
    Returns None after telling the operator why (nothing typed, or no terminal to ask on); the caller then stops with "nothing done" status.
    """
    if given:
        return " ".join(given)
    try:
        typed = input("Account ID the person quoted: ").strip()
    except EOFError:  # no terminal (a pipe, a scheduler): there is nobody to ask
        typed = ""
    if not typed:
        print(f"No account ID given. {nothing_done}", file=sys.stderr)
        return None
    return typed
