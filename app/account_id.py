"""The account ID: a secret that proves "I own this account" when someone asks us to delete it.

Why it exists: the only things that tell accounts apart are the SteamID and the display name, and both are public.
If deletion were requested by SteamID, anyone could have anyone else's data removed.
So every user gets an ID of our own, visible only to them while signed in.
The privacy policy says that it is what a deletion request must quote when the person can no longer sign in (Steam trouble, a banned or deleted Steam account).

It is stored *encrypted*, not hashed, because the owner must be able to read it back later; hashing would make it unrecoverable.
The encryption key (`USER_ID_ENCRYPTION_KEY`) is separate from the cookie secret on purpose, see app/config.py.
What this protects against: a stolen database dump or backup alone does not reveal the IDs.
What it does not: an attacker who has the running app's environment has the key as well.

The ID is 20 characters from an alphabet without look-alikes (no 0/O, 1/I), about 100 bits, shown in groups of five: `K7M2P-XQ4RT-9HWNB-3DFZC`.
It is meant to be copied into an email, so people will retype it: `normalize` accepts any case, spaces and hyphens.
"""

import hmac
import secrets

from cryptography.fernet import Fernet

from app.config import settings

# 32 symbols, so every character carries exactly 5 bits; 0/O and 1/I are left out because they get misread when copied by eye.
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_LENGTH = 20
_GROUP = 5


def new_account_id() -> str:
    """A fresh random ID in its display form (groups of five separated by hyphens)."""
    raw = "".join(secrets.choice(_ALPHABET) for _ in range(_LENGTH))
    return "-".join(raw[i : i + _GROUP] for i in range(0, _LENGTH, _GROUP))


def normalize(text: str) -> str:
    """What a person typed, reduced to the canonical form: upper case, without spaces or hyphens.
    Does not check that the result is a valid ID; comparing it with the stored one does that."""
    return "".join(ch for ch in text.upper() if ch not in " -\t\r\n")


def matches(stored_id: str, typed: str) -> bool:
    """Whether what a person typed is this ID.
    Constant-time, so the comparison does not leak how many leading characters were right."""
    return hmac.compare_digest(normalize(stored_id).encode(), normalize(typed).encode())


def encrypt(account_id: str) -> str:
    """The text to store in `users.account_id_encrypted`."""
    return Fernet(settings.user_id_encryption_key).encrypt(account_id.encode()).decode()


def decrypt(token: str) -> str:
    """The ID behind a stored token.

    Raises `cryptography.fernet.InvalidToken` if the token was not made with the current key (wrong or changed key, or a damaged value);
    callers must not treat that as "no such ID", because with a wrong key *every* lookup would fail the same way.
    """
    return Fernet(settings.user_id_encryption_key).decrypt(token.encode()).decode()
