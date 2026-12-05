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


def answer(stored: crud.StoredFlags | None) -> dict:
    """What the page gets: `{"enabled": bool, "topics": {...} or null}`; null means "never checked" (the button is shown)."""
    return {"enabled": client.enabled(), "topics": logic.summarise(stored.votes, stored.listed) if stored is not None else None}


async def flags_for_details(db: Session, appid: int) -> dict:
    """The part of the details answer: whether the feature is on and, if a fresh copy is stored, the three badges. Never calls DoesTheDogDie."""
    if not client.enabled():
        return {"enabled": False, "topics": None}
    return answer(await run_db(crud.get_content_flags, db, appid, cutoff()))
