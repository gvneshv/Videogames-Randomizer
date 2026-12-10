"""What the two routers share about content warnings: the freshness cutoff and the shape of the answer the page gets.

Lives here and not in a router because routers do not import each other (docs/ARCHITECTURE.md, section 2).
"""

import datetime

from sqlalchemy.orm import Session

from app.db import crud
from app.db.session import run_db
from app.doesthedogdie import client, logic


def cutoff() -> datetime.datetime:
    """Stored counts older than this are not shown and are fetched again (naive UTC, like every stored timestamp)."""
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) - datetime.timedelta(days=logic.FLAGS_MAX_AGE_DAYS)


def stored_copy(db: Session, appid: int) -> crud.StoredFlags | None:
    """The stored counts of a game if they are fresh AND cover every topic we show now, else None (ask again).
    A copy made before a topic was added has no row for it, which would otherwise read as "nobody voted"."""
    stored = crud.get_content_flags(db, appid, cutoff())
    if stored is None or not set(logic.ALL_TOPIC_IDS) <= stored.votes.keys():
        return None
    return stored


def answer(stored: crud.StoredFlags | None) -> dict:
    """What the page gets: `{"enabled": bool, "topics": {...} or null, "item": int or null}`; null topics mean "never checked" (the button is shown).
    `item` is the id of the game's page on DoesTheDogDie.com, null when no page was found: the card links to a page only when one is known to exist."""
    if stored is None:
        return {"enabled": client.enabled(), "topics": None, "item": None}
    return {"enabled": client.enabled(), "topics": logic.summarise(stored.votes, stored.listed), "item": stored.item_id}


async def flags_for_details(db: Session, appid: int) -> dict:
    """The part of the details answer: whether the feature is on and, if a fresh copy is stored, the three badges. Never calls DoesTheDogDie."""
    if not client.enabled():
        return {"enabled": False, "topics": None}
    return answer(await run_db(stored_copy, db, appid))