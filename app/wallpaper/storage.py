"""Where a person's generated wallpaper lives on disk.

One file per person, `<media_dir>/wallpapers/<steamid>.jpg`, replaced whenever they make a new one (docs/ARCHITECTURE.md, section 7).
The file is the only record that a wallpaper exists: whether it is USED is the `users.use_wallpaper` choice, kept apart on purpose.
routers/wallpaper.py serves and writes it; the account deletion, the purge and the data export find it through `wallpaper_path`.
"""

import datetime
import os
import time
from pathlib import Path

from app.config import settings


def wallpaper_path(steamid: str, media_dir: str | Path | None = None) -> Path:
    """The file a user's wallpaper is (or would be) stored in.

    The name is built from the SteamID only after checking it is all ASCII digits, as a real SteamID64 is.
    The ID reaches us from a cookie and from the database; anything with a slash or `..` in it must never become part of a path.
    """
    if not (steamid.isascii() and steamid.isdigit()):
        raise ValueError(f"not a SteamID: {steamid!r}")
    root = Path(settings.media_dir if media_dir is None else media_dir)
    return root / "wallpapers" / f"{steamid}.jpg"


def wallpaper_version(steamid: str, media_dir: str | Path | None = None) -> int | None:
    """None if the person has no wallpaper; otherwise a number that changes every time the file is replaced (its modification time, in nanoseconds).

    It goes into the image's address (`/wallpaper.jpg?v=...`), so a browser can keep the picture for a year and still fetch the new one the moment there is one.
    One `stat`, no read of the file.
    """
    try:
        return wallpaper_path(steamid, media_dir).stat().st_mtime_ns
    except FileNotFoundError:
        return None


#: How long after making a wallpaper a person has to wait before making another. Each build downloads ~150 covers from Valve, so this is
#  what keeps us a polite guest there (the per-address limit in app/ratelimit.py is only the backstop for failed tries and scripts).
COOLDOWN = datetime.timedelta(days=1)


def cooldown_remaining(steamid: str, media_dir: str | Path | None = None, now_ns: int | None = None) -> datetime.timedelta:
    """How long until this person may make a new wallpaper; zero if they may now (including: they have none yet).

    Read off the file's modification time, so there is no second record to keep in step with it:
    a deleted account (its file goes too) or an operator removing the file lifts the wait, which is the right outcome for both. `now_ns` is injectable for tests.
    """
    made = wallpaper_version(steamid, media_dir)
    if made is None:
        return datetime.timedelta(0)
    age = datetime.timedelta(microseconds=((time.time_ns() if now_ns is None else now_ns) - made) / 1000)
    return max(COOLDOWN - age, datetime.timedelta(0))


def save_wallpaper(steamid: str, data: bytes, media_dir: str | Path | None = None) -> None:
    """Store the person's wallpaper, replacing the one they had.

    Written beside the target and renamed over it, so a reader (the page background, a download) sees either the old picture or the whole new one, never half of it,
    and a crash mid-write leaves the old wallpaper untouched. Blocking file I/O: call it through `asyncio.to_thread`.
    """
    target = wallpaper_path(steamid, media_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".jpg.part")
    try:
        partial.write_bytes(data)
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)
