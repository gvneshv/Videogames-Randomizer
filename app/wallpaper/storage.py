"""Where a user's generated wallpaper lives on disk.

One file per user, `<media_dir>/wallpapers/<steamid>.jpg`, overwritten on regeneration (docs/ARCHITECTURE.md, section 7).
The wallpaper endpoint will build on this too; today only the account deletion uses it.
"""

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
