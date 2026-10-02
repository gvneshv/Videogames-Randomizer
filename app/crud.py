"""Plain synchronous DB access functions.

Kept separate from app/main.py so they're easy to unit test directly against an in-memory SQLite DB without spinning up the FastAPI app.
"""

from collections.abc import Collection
from typing import cast

from sqlalchemy import func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.models import Game, User, UserGame
from app.steam_client import Game as SteamGame


def get_or_create_user(db: Session, steamid: str) -> User:
    user = db.get(User, steamid)
    if user is None:
        user = User(steamid=steamid)
        db.add(user)
        db.commit()
    return user


def set_persona_name(db: Session, steamid: str, name: str) -> None:
    """Store the user's current Steam display name (display only, see User.persona_name)."""
    user = get_or_create_user(db, steamid)
    user.persona_name = name
    db.commit()


def get_persona_name(db: Session, steamid: str) -> str | None:
    user = db.get(User, steamid)
    return user.persona_name if user else None


def upsert_owned_games(db: Session, steamid: str, owned_games: list[SteamGame]) -> None:
    """Sync a user's fetched Steam library into the DB.

    Safe to call repeatedly: existing Game rows and UserGame flags (included_in_random, completed) are left untouched.
    Only games not seen before for this user get a new UserGame row with defaults.
    """
    for owned in owned_games:
        game = db.get(Game, owned.appid)
        if game is None:
            game = Game(appid=owned.appid, name=owned.name)
            db.add(game)
        elif game.name != owned.name:
            # Steam occasionally renames a game (rare, but happens); keep it current.
            game.name = owned.name

        user_game = db.get(UserGame, (steamid, owned.appid))
        if user_game is None:
            db.add(UserGame(steamid=steamid, appid=owned.appid))

    db.commit()


def get_user_games(db: Session, steamid: str, *, included_only: bool = False) -> list[Game]:
    stmt = select(Game).join(UserGame).where(UserGame.steamid == steamid)
    if included_only:
        stmt = stmt.where(UserGame.included_in_random.is_(True))
    return list(db.scalars(stmt))


def get_user_library(db: Session, steamid: str) -> list[tuple[Game, bool]]:
    """Return every game the user owns as (Game, included_in_random) pairs, sorted by name for display.

    Sorted in Python with casefold() rather than ORDER BY lower(name):
    SQLite's lower() only handles ASCII, so non-Latin titles (Cyrillic, CJK) would sort inconsistently between SQLite and Postgres.
    """
    stmt = select(Game, UserGame.included_in_random).join(UserGame).where(UserGame.steamid == steamid)
    rows = [(game, included) for game, included in db.execute(stmt)]
    return sorted(rows, key=lambda row: row[0].name.casefold())


def set_included(db: Session, steamid: str, appids: Collection[int], included: bool) -> int:
    """Set included_in_random for the given appids, for this user only. Returns how many rows matched.

    The steamid filter is what keeps this safe:
    appids the user doesn't own (or that belong to other users) simply match nothing, so a forged request can't touch anyone else's flags.
    One UPDATE covers the whole batch, which matters because the UI sends every pending change at once when the user presses Apply.
    (The IN list is bounded by SQLite's ~32k bound-variable limit - far above any real Steam library.)
    """
    if not appids:
        return 0
    stmt = (
        update(UserGame)
        .where(UserGame.steamid == steamid, UserGame.appid.in_(appids))
        .values(included_in_random=included)
    )
    # Session.execute() is typed as the generic Result, but UPDATE/DELETE statements return a CursorResult at runtime, which is what carries .rowcount.
    # The cast is for type checkers only.
    result = cast(CursorResult, db.execute(stmt))
    db.commit()
    return result.rowcount


def count_included(db: Session, steamid: str) -> int:
    """How many of the user's games are currently in the random pool."""
    stmt = select(func.count()).select_from(UserGame).where(
        UserGame.steamid == steamid, UserGame.included_in_random.is_(True)
    )
    return db.scalar(stmt) or 0