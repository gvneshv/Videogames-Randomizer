"""A copy of everything the service holds about one person, in a form they can use: the answer to "send me my data" (GDPR access and portability requests).

What comes out is a ZIP with three files:

- `account.json`  everything, structured and exact (dates in ISO 8601 UTC, names unchanged).
                  This is the portable form: machine-readable, so another service can read it.
- `games.csv`     the library as a spreadsheet.
                  UTF-8 with a byte-order mark, which is what makes Excel show Cyrillic and other non-Latin game names correctly.
- `README.txt`    plain-language description of every field, what is NOT in the copy and why, and how to open the files.
- `wallpaper.jpg` only if the person has a generated wallpaper (it is something we hold about them).

Two layers, so the same code serves the operator's command today (app/account/export.py) and a "Download my data" button in the account settings later:
`collect` reads the database into a plain dict, `build_zip` turns that into the ZIP bytes.
Neither prints, logs or decides who may ask:
the caller must already have established that the requester owns the account (the command does it with the account ID; a signed-in session does it by itself).

Whenever a column is added to `users`, `user_games`, `user_sessions`, `folders`, `folder_games`, `wishlist_games` or `user_achievements`, `user_achievement_steps`,
it must be added here as well (or explicitly left out, with the reason):
`tests/ops/test_data_export.py` fails until it is, and `tests/api/test_legal.py` fails until the privacy policy mentions it, so a copy can never silently be incomplete.
"""

from __future__ import annotations

import csv
import datetime
import io
import json
import re
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.account import account_id
from app.config import settings
from app.achievements.catalogue import BY_KEY
from app.db.models import Folder, FolderGame, Game, User, UserAchievement, UserAchievementStep, UserGame, UserSession, WishlistGame
from app.wallpaper.storage import wallpaper_path

FORMAT_VERSION = 1

# A copy on disk is called `<steamid>.zip` (a SteamID is 17 digits and unique, so one person never has two),
# possibly with a leading dot and `.tmp` while it is being written.
# The cleanup command deletes only names of this exact shape, so a mistyped EXPORT_DIR can never make it remove anything else.
EXPORT_FILE_RE = re.compile(r"^\.?\d{17}\.zip(\.tmp)?$")


def export_filename(steamid: str) -> str:
    """The file name of this person's copy.
    Refuses anything but 17 digits, because the name ends up in a path."""
    name = f"{steamid}.zip"
    if not EXPORT_FILE_RE.fullmatch(name):
        raise ValueError(f"not a SteamID: {steamid!r}")
    return name

# Column of the `users` table -> name in the export.
# Every column must be here; "steamid" is the key of the account.
USER_FIELDS: Mapping[str, str] = {
    "steamid": "steam_id",
    "created_at": "account_created_at",
    "persona_name": "steam_display_name",
    "last_synced_at": "library_last_fetched_at",
    "last_seen": "last_seen_at",
    "use_wallpaper": "use_wallpaper",
    "terms_accepted_at": "terms_accepted_at",
    "wishlist_fetched_at": "wishlist_last_fetched_at",
    "promises_kept": "promises_kept",
    "promises_broken": "promises_broken",
    "cooldown_hits": "fetch_presses_during_cooldown",
    # Stored encrypted; the person gets the readable form (they could read it on the main page anyway).
    # Exported under another name, see `collect`.
    "account_id_encrypted": "account_id",
}

# Column of `user_games` -> name in the export.
# "steamid" is left out because every game here is the account's own, and "appid"/"name" come from the shared `games` table.
GAME_FIELDS: Mapping[str, str] = {
    "appid": "steam_app_id",
    "included_in_random": "in_random_pool",
    "completed": "completed",
    "hidden": "hidden",
    "locked_at": "locked_in_at",
    "kept_at": "promise_kept_at",
    "added_at": "added_at",
}
# Column of `user_sessions` -> name in the export (the signed-in devices, "sign_ins").
# "id" is left out on purpose: it is the secret half of a login (the cookie names it), so a copy of the data must not contain a working credential for other devices.
# "steamid" is left out because every sign-in here is the account's own.
SESSION_FIELDS: Mapping[str, str] = {
    "created_at": "signed_in_at",
    "last_used": "last_used_at",
    "device": "browser",
}
# Column of `folders` -> name in the export.
# `id` is left out (it only means something inside our database) and `steamid` is the account itself.
FOLDER_FIELDS: Mapping[str, str] = {
    "name": "name",
    "created_at": "created_at",
}
# Column of `folder_games` -> name in the export, for each game in a folder.
# `folder_id` is the folder the entry sits under, `steamid` is the account itself.
FOLDER_GAME_FIELDS: Mapping[str, str] = {
    "appid": "steam_app_id",
    "added_at": "added_at",
}
# Column of `wishlist_games` -> name in the export ("wishlist").
# `steamid` is the account itself; the name and the price come from the shared `games` table, like a library game's name.
WISHLIST_FIELDS: Mapping[str, str] = {
    "appid": "steam_app_id",
    "priority": "priority",
    "date_added": "added_to_steam_wishlist_at",
    "included_in_pick": "ticked_for_next_purchase",
}
# Column of `user_achievements` -> name in the export ("achievements").
# `steamid` is the account itself.
# "key" is the achievement's family in the catalogue and "tier" the step reached;
# the name and text the person saw are added from the catalogue (not stored), so the copy is readable on its own.
ACHIEVEMENT_FIELDS: Mapping[str, str] = {
    "key": "achievement",
    "tier": "step_reached",
    "earned_at": "reached_at",
    "seen_at": "notice_shown_at",
}
# Column of `user_achievement_steps` -> name in the export (a "steps" list inside each achievement).
# `steamid` and `key` are the account and the achievement the list sits in; "tier" is the step.
ACHIEVEMENT_STEP_FIELDS: Mapping[str, str] = {
    "tier": "step",
    "earned_at": "reached_at",
}
# The games.csv stays the short, spreadsheet-friendly list: it has no "promise_kept_at" (that is in the JSON only).
GAME_CSV_COLUMNS = ["steam_app_id", "name", "in_random_pool", "completed", "hidden", "locked_in_at", "added_at"]

# A spreadsheet treats a cell that starts with one of these as a formula, and a game's name comes from whoever published it
# (CSV injection, https://owasp.org/www-community/attacks/CSV_Injection).
# In the CSV only, such a name gets a leading apostrophe, which Excel shows as plain text;
# the JSON keeps the exact name.
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def _iso(value: datetime.datetime | None) -> str | None:
    """The database holds naive UTC datetimes (see models.utcnow); say so explicitly in the export."""
    return value.replace(microsecond=0).isoformat() + "Z" if value else None


def collect(db: Session, steamid: str, media_dir: str | Path | None = None, now: datetime.datetime | None = None) -> dict | None:
    """Everything held about this account as a plain dict, or None if there is no such account.
    Reads only; changes nothing.

    Raises InvalidToken if the stored account ID cannot be decrypted with the current key (see account_id.decrypt).
    """
    user = db.get(User, steamid)
    if user is None:
        return None

    rows = db.execute(
        select(Game.appid, Game.name, UserGame.included_in_random, UserGame.completed, UserGame.hidden, UserGame.locked_at, UserGame.kept_at, UserGame.added_at)
        .join(UserGame, UserGame.appid == Game.appid)
        .where(UserGame.steamid == steamid)
    ).all()
    games = sorted(
        (
            {
                GAME_FIELDS["appid"]: row.appid,
                "name": row.name,
                GAME_FIELDS["included_in_random"]: row.included_in_random,
                GAME_FIELDS["completed"]: row.completed,
                GAME_FIELDS["hidden"]: row.hidden,
                GAME_FIELDS["locked_at"]: _iso(row.locked_at),
                GAME_FIELDS["kept_at"]: _iso(row.kept_at),
                GAME_FIELDS["added_at"]: _iso(row.added_at),
            }
            for row in rows
        ),
        key=lambda game: (game["name"].casefold(), game[GAME_FIELDS["appid"]]),
    )

    # Every membership, hidden games included: a hidden game keeps its folders (models.FolderGame), so they are part of what is stored about the person.
    members: dict[int, list[dict]] = {}
    for member in db.scalars(select(FolderGame).where(FolderGame.steamid == steamid).order_by(FolderGame.appid)):
        members.setdefault(member.folder_id, []).append(
            {FOLDER_GAME_FIELDS["appid"]: member.appid, FOLDER_GAME_FIELDS["added_at"]: _iso(member.added_at)}
        )
    folders = [
        {FOLDER_FIELDS["name"]: folder.name, FOLDER_FIELDS["created_at"]: _iso(folder.created_at), "games": members.get(folder.id, [])}
        for folder in sorted(db.scalars(select(Folder).where(Folder.steamid == steamid)), key=lambda folder: (folder.name.casefold(), folder.id))
    ]

    wishlist_rows = db.execute(
        select(Game.name, WishlistGame.appid, WishlistGame.priority, WishlistGame.date_added, WishlistGame.included_in_pick)
        .join(WishlistGame, WishlistGame.appid == Game.appid)
        .where(WishlistGame.steamid == steamid)
    ).all()
    wishlist = [
        {
            WISHLIST_FIELDS["appid"]: row.appid,
            "name": row.name,
            WISHLIST_FIELDS["priority"]: row.priority,
            WISHLIST_FIELDS["date_added"]: _iso(row.date_added),
            WISHLIST_FIELDS["included_in_pick"]: row.included_in_pick,
        }
        for row in sorted(wishlist_rows, key=lambda row: (row.name.casefold(), row.appid))
    ]

    sign_ins = [
        {SESSION_FIELDS["created_at"]: _iso(s.created_at), SESSION_FIELDS["last_used"]: _iso(s.last_used), SESSION_FIELDS["device"]: s.device}
        for s in db.scalars(select(UserSession).where(UserSession.steamid == steamid).order_by(UserSession.last_used.desc(), UserSession.id))
    ]

    steps_by_key: dict[str, list[dict[str, Any]]] = {}
    for step_row in db.scalars(
        select(UserAchievementStep).where(UserAchievementStep.steamid == steamid).order_by(UserAchievementStep.key, UserAchievementStep.tier)
    ):
        steps_by_key.setdefault(step_row.key, []).append(
            {ACHIEVEMENT_STEP_FIELDS["tier"]: step_row.tier, ACHIEVEMENT_STEP_FIELDS["earned_at"]: _iso(step_row.earned_at)}
        )
    achievements = []
    for row in db.scalars(select(UserAchievement).where(UserAchievement.steamid == steamid)):
        family = BY_KEY.get(row.key)
        step = family.tiers[min(row.tier, len(family.tiers)) - 1] if family else None
        achievements.append(
            {
                ACHIEVEMENT_FIELDS["key"]: row.key,
                "name": step.name if step else None,
                ACHIEVEMENT_FIELDS["tier"]: row.tier,
                ACHIEVEMENT_FIELDS["earned_at"]: _iso(row.earned_at),
                ACHIEVEMENT_FIELDS["seen_at"]: _iso(row.seen_at),
                "steps": steps_by_key.get(row.key, []),
            }
        )
    achievements.sort(key=lambda entry: entry[ACHIEVEMENT_FIELDS["key"]])

    generated = (now or datetime.datetime.now(datetime.timezone.utc)).replace(tzinfo=None)
    return {
        "export": {"format_version": FORMAT_VERSION, "service": settings.site_name, "generated_at": _iso(generated)},
        "account": {
            USER_FIELDS["steamid"]: user.steamid,
            USER_FIELDS["persona_name"]: user.persona_name,
            USER_FIELDS["account_id_encrypted"]: account_id.decrypt(user.account_id_encrypted) if user.account_id_encrypted else None,
            USER_FIELDS["created_at"]: _iso(user.created_at),
            USER_FIELDS["last_synced_at"]: _iso(user.last_synced_at),
            USER_FIELDS["last_seen"]: _iso(user.last_seen),
            USER_FIELDS["use_wallpaper"]: user.use_wallpaper,
            USER_FIELDS["terms_accepted_at"]: _iso(user.terms_accepted_at),
            USER_FIELDS["wishlist_fetched_at"]: _iso(user.wishlist_fetched_at),
            USER_FIELDS["promises_kept"]: user.promises_kept,
            USER_FIELDS["promises_broken"]: user.promises_broken,
            USER_FIELDS["cooldown_hits"]: user.cooldown_hits,
        },
        "games": games,
        "folders": folders,
        "wishlist": wishlist,
        "achievements": achievements,
        "sign_ins": sign_ins,
        "files": {"wallpaper": wallpaper_path(steamid, media_dir).is_file()},
    }


def _csv_cell(value: object) -> object:
    if isinstance(value, str) and value.startswith(_FORMULA_STARTS):
        return "'" + value
    return value


def games_csv(games: list[dict]) -> bytes:
    """The library as CSV bytes: UTF-8 with a BOM (for Excel), a header row, booleans as true/false, CRLF line ends."""
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(GAME_CSV_COLUMNS)
    for game in games:
        writer.writerow([_csv_cell(game[column]) if column not in ("in_random_pool", "completed", "hidden") else str(game[column]).lower() for column in GAME_CSV_COLUMNS])
    return b"\xef\xbb\xbf" + out.getvalue().encode("utf-8")


def readme_text(data: dict) -> str:
    contact = settings.contact_email or "the contact details on the author's GitHub profile (https://github.com/gvneshv)"
    return f"""A copy of the data {data["export"]["service"]} holds about your account
generated {data["export"]["generated_at"]} (UTC), format version {FORMAT_VERSION}.

This copy contains your private account ID.
Keep it as private as the ID itself.

FILES
  account.json   Everything below in one structured file.
                 Dates are ISO 8601 in UTC (for example 2026-10-27T18:30:00Z).
  games.csv      Your library as a spreadsheet: one row per game.
                 It opens in Excel, LibreOffice and Google Sheets.
                 In the spreadsheet only, a game name that starts with = + - or @ has an apostrophe put in front,
                 so that the program shows it as text and never as a formula. account.json has the exact names.
  wallpaper.jpg  Only present if you generated a wallpaper.

FIELDS
  account
    steam_id                 Your SteamID, from Steam when you signed in.
    steam_display_name       Your Steam display name, as last fetched.
    account_id               Your account ID (the secret that proves a deletion request comes from you).
    account_created_at       When your account was created here (first sign-in).
    library_last_fetched_at  When you last pressed "Fetch my games" (empty if never).
    wishlist_last_fetched_at When you last pressed "Fetch wishlist" (empty if never).
    last_seen_at             The last time you used the service while signed in (recorded at most once a day). Accounts unused for a year are deleted.
    terms_accepted_at        When you first accepted the Terms of Service and the Privacy Policy by ticking the box at sign-in (empty if you have not signed in since the box was added).
    use_wallpaper            true if your own wallpaper is your page background, false if the default background is.
    promises_kept            How many times you locked yourself in with a game and then completed it.
    promises_broken          How many times you gave up on a game you had locked yourself in with (including hiding it, or Steam no longer listing it).
    fetch_presses_during_cooldown  How many times you pressed "Fetch my games" while it was still cooling down and were asked to wait.
  games (one entry per game in your library)
    steam_app_id             Steam's number for the game.
    name                     The game's name, from Steam.
    in_random_pool           Whether the game is ticked to be picked at random.
    completed                Whether it is marked as completed.
    hidden                   Whether you hid it (or a fetch no longer found it in your Steam library); hidden games are kept, just not shown or picked.
    locked_in_at             When you locked yourself in with the game ("Lock me in"); empty unless it is locked in right now.
    promise_kept_at          When you completed the game while locked in with it (a kept promise); empty otherwise, and emptied again if you take that completion back.
    added_at                 When the game first appeared in your library here.
  folders (one entry per folder you made; "games" lists the games in it, hidden ones too)
    name                     The folder's name, as you typed it.
    created_at               When you made it.
    games                    The games in it: steam_app_id (Steam's number for the game; the name is in "games" above) and added_at (when you put it in the folder).
  wishlist (one entry per game on your Steam wishlist, as of your last fetch; games you do not own)
    steam_app_id             Steam's number for the game.
    name                     The game's name, from Steam.
    priority                 The order number Steam gives the game on your wishlist (0 if you never ordered it).
    added_to_steam_wishlist_at  When you put the game on your Steam wishlist, as Steam reports it (empty if Steam did not say).
    ticked_for_next_purchase Whether the game is ticked to be picked by "Next I'm buying".
  achievements (one entry per achievement you have earned)
    achievement              Which achievement it is (a short code).
    name                     Its name on the page, at the step you have reached.
    step_reached             The highest step you have reached (1 is the first); it never goes down, even if the number behind it does.
    reached_at               When you reached that step.
    notice_shown_at          When the page showed you the notice for it (empty if it has not yet).
    steps                    Every step you have reached in it, each with step (1 is the first) and reached_at (when).
  sign_ins (one entry per browser or device where you are signed in; "Active sessions" in your settings)
    signed_in_at             When that sign-in started.
    last_used_at             The last day it was used (recorded at most once a day).
    browser                  A short description of the browser, such as "Firefox on Linux", guessed from what the browser says about itself.
  files
    wallpaper                Whether a generated wallpaper is included in this ZIP.

NOT INCLUDED
  - Server logs (IP addresses, request times).
    They are not linked to your account and are deleted after a short time, see the Privacy Policy.
  - Request counters used for rate limiting.
    They live in memory for a short time and are never written to the database.
  - Backups, which are copies of the same data and are replaced on a schedule.
  - Your Steam password, tokens and email address: we never receive them.
  - Information that is not about you, such as the shared list of game names.

QUESTIONS
  See the Privacy Policy on the site, or write to {contact}.
"""


def build_zip(data: dict, wallpaper_bytes: bytes | None = None) -> bytes:
    """The export as ZIP bytes. `data` comes from `collect`; the wallpaper is added only if given."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("README.txt", readme_text(data).replace("\n", "\r\n"))
        archive.writestr("account.json", json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        archive.writestr("games.csv", games_csv(data["games"]))
        if wallpaper_bytes is not None:
            archive.writestr("wallpaper.jpg", wallpaper_bytes)
    return buffer.getvalue()