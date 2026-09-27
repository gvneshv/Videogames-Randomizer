"""Plain synchronous DB access functions.

Kept separate from app/main.py so they're easy to unit test directly against an in-memory SQLite DB without spinning up the FastAPI app.
"""

from sqlalchemy import select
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
