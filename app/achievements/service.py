"""Awarding achievements and describing them for the page.

Two ways a badge is earned:
- by a count: `refresh` reads the person's counters (games in the library, wishlist size, promises kept ...),
  works out the step each family has reached (`evaluate`, pure) and stores any step that is higher than what they already hold (`award`).
  It runs when the page is shown and whenever the page asks again after a change (routers/achievements.py),
  so there is no hook to remember in each endpoint that changes a counter.
- by an event: `grant` gives a one-step badge (the first pick, the first folder, the Konami code) at the moment it happens.
- by honour: "The Chosen One" comes from `refresh` (kept promises, none broken, no betrayal), "Et tu, Brute?" from `dishonour` (a kept promise taken back),
  and "I was the more deceived" only from `dishonour` when the person already was the Chosen One.
  Honour cannot be earned after a betrayal, a betrayal can follow honour.

A badge is never taken back: `award` only ever raises a step.
The number can fall again (a game leaves the library) and the badge stays.
That has one consequence worth knowing: a count is only noticed when `refresh` runs, so a game that was added and removed again between two runs earns nothing.
The page runs it on load and after every change it makes, which is as close as a person can get.
"""

from __future__ import annotations

import datetime
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.achievements.catalogue import BY_KEY, CHOSEN_ONE_KEPT_PROMISES, FAMILIES, Family
from app.db.models import GameDetails, User, UserAchievement, UserAchievementStep, UserGame, WishlistGame

#: The PEGI ratings (as Steam words them) that make a completed game count for "rattle".
YOUNG_PEGI = ("3", "7")


def utcnow() -> datetime.datetime:
    """Naive UTC, the way the database holds time (see models.utcnow)."""
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def years_with_us(created_at: datetime.datetime, now: datetime.datetime) -> float:
    """Whole years since `created_at` plus how far the next year has got (0.0 to just under 1.0), by anniversary and not by 365 days.

    An account made on 29 February has its anniversary on 28 February in the years that have none.
    A clock that is behind `created_at` (a restored backup, say) counts as zero.
    """
    if now <= created_at:
        return 0.0

    def anniversary(year: int) -> datetime.datetime:
        try:
            return created_at.replace(year=year)
        except ValueError:  # 29 February
            return created_at.replace(year=year, day=28)

    whole = now.year - created_at.year
    if anniversary(created_at.year + whole) > now:
        whole -= 1
    start, end = anniversary(created_at.year + whole), anniversary(created_at.year + whole + 1)
    return whole + (now - start) / (end - start)


def counters(db: Session, steamid: str, now: datetime.datetime | None = None) -> dict[str, float]:
    """What each counted family counts, for this person, as of now.

    `library` counts every game of theirs, hidden ones too (a hidden game is still in their Steam library);
    `completed` is the games ticked completed;
    `completed_young` is those of them whose stored age rating is in `YOUNG_PEGI` (a game whose rating was never stored is not counted here).
    """
    now = now or utcnow()
    user = db.get(User, steamid)
    if user is None:
        return {}
    in_library = db.scalar(select(func.count()).select_from(UserGame).where(UserGame.steamid == steamid)) or 0
    completed = db.scalar(select(func.count()).select_from(UserGame).where(UserGame.steamid == steamid, UserGame.completed.is_(True))) or 0
    completed_young = db.scalar(
        select(func.count())
        .select_from(UserGame)
        .join(GameDetails, GameDetails.appid == UserGame.appid)
        .where(UserGame.steamid == steamid, UserGame.completed.is_(True), GameDetails.info["page"]["pegi"].as_string().in_(YOUNG_PEGI))
    ) or 0
    on_wishlist = db.scalar(select(func.count()).select_from(WishlistGame).where(WishlistGame.steamid == steamid)) or 0
    return {
        "promises_kept": user.promises_kept,
        "promises_broken": user.promises_broken,
        "completed": completed,
        "completed_young": completed_young,
        "library": in_library,
        "wishlist": on_wishlist,
        "years": years_with_us(user.created_at, now),
        "cooldown_hits": user.cooldown_hits,
    }


def completed_without_rating(db: Session, steamid: str, appids: Sequence[int]) -> list[int]:
    """The games among `appids` that this person has completed and for which no age rating answer is stored (so it is worth asking Steam).

    "No rating" as an answer from Steam is an answer: a stored store page whose `pegi` is None is not asked about again.
    Only the person's own completed games come back, so an arbitrary appid in a request costs no call to Steam and earns nothing.
    """
    if not appids:
        return []
    rows = db.execute(
        select(UserGame.appid, GameDetails.info)
        .outerjoin(GameDetails, GameDetails.appid == UserGame.appid)
        .where(UserGame.steamid == steamid, UserGame.appid.in_(appids), UserGame.completed.is_(True))
        .order_by(UserGame.appid)
    )
    return [appid for appid, info in rows if "pegi" not in ((info or {}).get("page") or {})]


def evaluate(values: Mapping[str, float]) -> dict[str, int]:
    """The step (1-based) each counted family has reached for these counter values; a family that has reached none is left out.
    Pure: no database, so the rules are easy to test."""
    reached: dict[str, int] = {}
    for family in FAMILIES:
        if family.counter is None or family.counter not in values:
            continue
        steps = sum(1 for tier in family.tiers if values[family.counter] >= tier.at)
        if steps:
            reached[family.key] = steps
    return reached


def award(db: Session, steamid: str, reached: Mapping[str, int], now: datetime.datetime | None = None) -> None:
    """Store the steps in `reached` that are new or higher than what the person holds.
    Never lowers a step.

    A new step clears `seen_at`, so the person is told about it, and every step between the old and the new one gets its own `user_achievement_steps` row with this moment
    (so a person who jumps from nothing to step 4 can still look at steps 1 to 3 afterwards).
    Two requests at the same moment can both find a row missing and both insert it: the primary key stops the second, which then reads again and finds the row.
    """
    if not reached:
        return
    now = now or utcnow()
    for attempt in (1, 2):
        held = {row.key: row for row in db.scalars(select(UserAchievement).where(UserAchievement.steamid == steamid))}
        changed = False
        for key, tier in reached.items():
            row = held.get(key)
            if row is None:
                db.add(UserAchievement(steamid=steamid, key=key, tier=tier, earned_at=now, seen_at=None))
                db.add_all(UserAchievementStep(steamid=steamid, key=key, tier=step, earned_at=now) for step in range(1, tier + 1))
                changed = True
            elif tier > row.tier:
                db.add_all(UserAchievementStep(steamid=steamid, key=key, tier=step, earned_at=now) for step in range(row.tier + 1, tier + 1))
                row.tier, row.earned_at, row.seen_at = tier, now, None
                changed = True
        if not changed:
            return
        try:
            db.commit()
            return
        except IntegrityError:
            db.rollback()
            if attempt == 2:
                raise


def grant(db: Session, steamid: str, key: str) -> bool:
    """Give a one-step badge that is earned by an event.
    True if it is new for this person.

    Raises KeyError for a key that is not in the catalogue and ValueError for one that is earned by a count (those go through `refresh`).
    """
    family = BY_KEY[key]
    if family.counter is not None or len(family.tiers) != 1:
        raise ValueError(f"{key!r} is earned by a count, not granted")
    already = db.get(UserAchievement, (steamid, key)) is not None
    award(db, steamid, {key: 1})
    return not already


def holds(db: Session, steamid: str, key: str) -> bool:
    """Whether the person has this badge (at any step)."""
    return db.get(UserAchievement, (steamid, key)) is not None


def dishonour(db: Session, steamid: str) -> bool:
    """A kept promise was taken back: give "Et tu, Brute?" (True if it is new), and, if the person had been "The Chosen One", also "I was the more deceived".

    Called by routers/library.py when `crud.take_back_kept` found something.
    The second badge is only for someone who fell from honour:
    a person who cheated first can never become the Chosen One (`refresh`), so there is nothing to be deceived about.
    """
    fresh = grant(db, steamid, "dishonor")
    if fresh and holds(db, steamid, "chosen_one"):
        grant(db, steamid, "deceived")
    return fresh


def count_cooldown_hit(db: Session, steamid: str) -> None:
    """One more press of "Fetch my games" while it was cooling down.
    One atomic UPDATE, so two presses at once both count."""
    db.execute(update(User).where(User.steamid == steamid).values(cooldown_hits=User.cooldown_hits + 1))
    db.commit()


def refresh(db: Session, steamid: str, now: datetime.datetime | None = None) -> dict[str, float]:
    """Award whatever the person's counters now add up to; returns the counters (for `describe`)."""
    now = now or utcnow()
    values = counters(db, steamid, now)
    award(db, steamid, evaluate(values), now)
    # The honour badge is not a count: it needs the counts AND the absence of a betrayal, and a betrayal closes the door for good.
    if values.get("promises_kept", 0) >= CHOSEN_ONE_KEPT_PROMISES and values.get("promises_broken", 0) == 0 and not holds(db, steamid, "dishonor"):
        grant(db, steamid, "chosen_one")
    return values


def mark_seen(db: Session, steamid: str, keys: Sequence[str], now: datetime.datetime | None = None) -> int:
    """Record that the notice was shown for these badges (only the ones still unannounced).
    Returns how many rows changed."""
    if not keys:
        return 0
    result = db.execute(
        update(UserAchievement)
        .where(UserAchievement.steamid == steamid, UserAchievement.key.in_(list(keys)), UserAchievement.seen_at.is_(None))
        .values(seen_at=now or utcnow())
    )
    db.commit()
    return int(getattr(result, "rowcount", 0) or 0)


def _number(value: float) -> int | float:
    """A whole count as an int, the years with two decimals."""
    return int(value) if float(value).is_integer() else round(value, 2)


def _progress(family: Family, step: int, values: Mapping[str, float]) -> dict[str, Any] | None:
    """How far the person is from the NEXT step of a counted family, or None for a one-step badge and for the top step."""
    if family.counter is None or family.counter not in values or len(family.tiers) == 1 or step >= len(family.tiers):
        return None
    return {"current": _number(min(values[family.counter], family.tiers[step].at)), "next_at": family.tiers[step].at, "unit": family.unit}


def _stamp(moment: datetime.datetime) -> str:
    """A naive-UTC database time as ISO 8601 with a Z, which is what `new Date()` in the browser reads as UTC."""
    return moment.replace(microsecond=0).isoformat() + "Z"


def describe(db: Session, steamid: str, values: Mapping[str, float]) -> list[dict[str, Any]]:
    """The earned badges in catalogue order, as the page needs them: name, text, picture, colour level, progress and whether the notice is still to be shown.

    Only what the person has earned is listed (a locked badge would give the jokes away).
    A badge whose family the catalogue no longer has, or whose stored step is beyond the catalogue's last, is skipped or clamped rather than failing the page.
    """
    held = {row.key: row for row in db.scalars(select(UserAchievement).where(UserAchievement.steamid == steamid))}
    dates: dict[tuple[str, int], datetime.datetime] = {
        (row.key, row.tier): row.earned_at for row in db.scalars(select(UserAchievementStep).where(UserAchievementStep.steamid == steamid))
    }
    out: list[dict[str, Any]] = []
    for family in FAMILIES:
        row = held.get(family.key)
        if row is None or row.tier < 1:
            continue
        step = min(row.tier, len(family.tiers))
        tier = family.tiers[step - 1]
        # Every step the person has reached, oldest first, the current one last: what the dialog pages through.
        # A step without its own row (a table older than the steps) is dated like the current one, which is the best we know.
        history = [
            {
                "tier": number,
                "icon": earlier.icon,
                "name": earlier.name,
                "text": earlier.text,
                "level": earlier.level,
                "earned_at": _stamp(dates.get((family.key, number), row.earned_at)),
            }
            for number, earlier in enumerate(family.tiers[:step], start=1)
        ]
        out.append(
            {
                "key": family.key,
                "tier": step,
                "tiers": len(family.tiers),
                "icon": tier.icon,
                "name": tier.name,
                "text": tier.text,
                "level": tier.level,
                "earned_at": history[-1]["earned_at"],
                "history": history,
                "new": row.seen_at is None,
                "top": len(family.tiers) > 1 and step == len(family.tiers),
                "progress": _progress(family, step, values),
            }
        )
    return out