"""Erase one person's account from the running app: the wallpaper file first, then the database rows.

The same two steps, in the same order, as the operator command (app/account/delete.py) and the inactive-account purge (app/account/purge_inactive.py).
The wallpaper goes first because it is regenerable derived data, and once the rows are gone nothing can lead back to the file,
so deleting it last could leave an orphan that nothing would ever clean up.
The rows then go in one transaction (`crud.delete_user`: `user_games` and `user_sessions`, then `users`).
If something fails part-way nothing is stuck: calling this again finishes the job.

It does blocking file and database work, so call it through `run_db`, never directly from an `async def` route.
"""

from sqlalchemy.orm import Session

from app.db import crud
from app.wallpaper.storage import wallpaper_path


def erase_account(db: Session, steamid: str) -> int | None:
    """Delete the person's wallpaper file and everything stored about them.
    Returns how many games they had, or None if there was no such user (e.g. a repeated call after a success).
    """
    wallpaper_path(steamid).unlink(missing_ok=True)
    return crud.delete_user(db, steamid)