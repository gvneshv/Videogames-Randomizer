"""Plain synchronous DB access functions.

Kept separate from app/main.py so they're easy to unit test directly against an in-memory SQLite DB without spinning up the FastAPI app.
"""

import datetime
import math
import secrets
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple, TypeVar, cast

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.account import account_id
from app.db.models import Folder, FolderGame, Game, GameContentFlag, GameDetails, SteamTag, User, UserAchievement, UserAchievementStep, UserGame, UserSession, WishlistGame
from app.steam.client import Game as SteamGame
from app.steam.client import StoreDetails, StoreItem, WishlistEntry
from app.steam.pricing import PRICE_MAX_AGE


def get_or_create_user(db: Session, steamid: str) -> User:
    user = db.get(User, steamid)
    if user is None:
        user = User(steamid=steamid)
        db.add(user)
        db.commit()
    return user


def record_terms_acceptance(db: Session, steamid: str, now: datetime.datetime | None = None) -> bool:
    """Remember when this person first accepted the terms. True if the time was written now.

    Only fills an EMPTY value: the first acceptance is the one worth keeping, and a later sign-in must not move it.
    One conditional UPDATE, so it needs no read first and two simultaneous sign-ins cannot both write.
    Does nothing for an unknown SteamID: this must never create a user.
    `now` is injectable for tests.
    """
    result = cast(
        CursorResult,
        db.execute(update(User).where(User.steamid == steamid, User.terms_accepted_at.is_(None)).values(terms_accepted_at=now or utcnow())),
    )
    db.commit()
    return result.rowcount == 1


class SessionState(NamedTuple):
    """What a request needs to know about its user and its own sign-in, read in ONE query.

    `last_seen` and `session_last_used` decide on the daily refreshes.
    `session_last_used` is None when the cookie's session id matches no row of this user
    (signed out from the list, "Log out other devices", or an old cookie that has none):
    that cookie is not a login.
    """

    last_seen: datetime.datetime | None
    session_last_used: datetime.datetime | None = None
    # Rides along because every page asks for the wallpaper stylesheet (routers/wallpaper.py): one more column here instead of one more query there.
    use_wallpaper: bool = False


#: `last_seen` is written at most this often per user, so it costs one small UPDATE a day instead of one per request.
LAST_SEEN_INTERVAL = datetime.timedelta(days=1)


def get_session_state(db: Session, steamid: str, session_id: str | None = None) -> SessionState | None:
    """The user's `last_seen` and the sign-in's own `last_used`; None if there is no such user (never logged in, or deleted).
    Selects columns (not the objects), so every call reads the database instead of a possibly stale cached object:
    a device signed out a moment ago must be noticed on its very next request.

    The sign-in row is joined on BOTH its id and the user, so another user's session id never counts.
    `session_id=None` finds no row (that is what a cookie without one means).
    """
    row = db.execute(
        select(User.last_seen, UserSession.last_used, User.use_wallpaper)
        .select_from(User)
        .outerjoin(UserSession, and_(UserSession.id == session_id, UserSession.steamid == User.steamid))
        .where(User.steamid == steamid)
    ).first()
    return None if row is None else SessionState(row.last_seen, row.last_used, bool(row.use_wallpaper))


#: A person can have this many devices signed in at once; signing in on one more drops the one unused the longest.
MAX_SESSIONS_PER_USER = 20


def create_session(db: Session, steamid: str, device: str, expire_after: datetime.timedelta, now: datetime.datetime | None = None) -> str | None:
    """Record a new sign-in for this user and return its id (what goes in the cookie); None for an unknown SteamID: this must never create a user.

    Housekeeping happens here because signing in is the one moment that is both rare and about this user:
    their sign-ins unused for longer than `expire_after` are dead anyway (the cookie expired), so they are deleted,
    and if more than `MAX_SESSIONS_PER_USER` remain, the least recently used go too. All in one transaction with the insert.
    `now` is injectable for tests.
    """
    if db.scalar(select(User.steamid).where(User.steamid == steamid)) is None:
        return None
    now = now or utcnow()
    db.execute(delete(UserSession).where(UserSession.steamid == steamid, UserSession.last_used < now - expire_after))
    keep = db.scalars(
        select(UserSession.id).where(UserSession.steamid == steamid).order_by(UserSession.last_used.desc(), UserSession.id).limit(MAX_SESSIONS_PER_USER - 1)
    ).all()
    db.execute(delete(UserSession).where(UserSession.steamid == steamid, UserSession.id.not_in(keep)))
    session_id = secrets.token_urlsafe(24)
    db.add(UserSession(id=session_id, steamid=steamid, device=device, created_at=now, last_used=now))
    db.commit()
    return session_id


def touch_session(db: Session, session_id: str, now: datetime.datetime | None = None) -> bool:
    """Record that this sign-in was used now, unless that was already recorded within `LAST_SEEN_INTERVAL`.
    True if the row was written.
    The same conditional UPDATE as `touch_last_seen`, for the same reasons (one small write a day, no read first, no race)."""
    now = now or utcnow()
    result = cast(CursorResult, db.execute(update(UserSession).where(UserSession.id == session_id, UserSession.last_used <= now - LAST_SEEN_INTERVAL).values(last_used=now)))
    db.commit()
    return result.rowcount == 1


def list_sessions(db: Session, steamid: str) -> list[UserSession]:
    """This user's sign-ins, most recently used first.
    `last_used` only moves once a day, so two devices used on the same day are told apart by when they signed in (newest first)."""
    return list(db.scalars(select(UserSession).where(UserSession.steamid == steamid).order_by(UserSession.last_used.desc(), UserSession.created_at.desc(), UserSession.id)))


def delete_session(db: Session, steamid: str, session_id: str) -> bool:
    """Sign one device out: delete the row, but only if it is THIS user's (a guessed or copied id must not touch anyone else's).
    True if a row was deleted."""
    result = cast(CursorResult, db.execute(delete(UserSession).where(UserSession.id == session_id, UserSession.steamid == steamid)))
    db.commit()
    return result.rowcount == 1


def revoke_other_sessions(db: Session, steamid: str, keep_session_id: str) -> int:
    """Sign every device of the user out EXCEPT the one with `keep_session_id` (the caller's own): delete their other sign-in rows, return how many went.

    That ends those logins, including a stolen or forgotten cookie, because a cookie is accepted only while its row exists (`get_session_state`).
    Another user's rows are never touched, and a `keep_session_id` that is not the user's own keeps nothing of theirs: every row goes.
    """
    result = cast(CursorResult, db.execute(delete(UserSession).where(UserSession.steamid == steamid, UserSession.id != keep_session_id)))
    db.commit()
    return result.rowcount


def revoke_all_sessions(db: Session, steamid: str) -> None:
    """Sign the user out everywhere: delete every one of their sign-in rows.
    Not offered on the page any more ("Log out other devices" keeps the current one, `revoke_other_sessions`); kept as the one call that ends every login of a user.

    That alone ends every login, including a stolen or forgotten cookie, because a cookie is accepted only while its row exists (`get_session_state`).
    A device that signs in again afterwards simply gets a new row.
    Another user's rows are never touched; an unknown SteamID changes nothing.
    """
    db.execute(delete(UserSession).where(UserSession.steamid == steamid))
    db.commit()


def touch_last_seen(db: Session, steamid: str, now: datetime.datetime | None = None) -> bool:
    """Record that this user is active now, unless that was already recorded within `LAST_SEEN_INTERVAL`.
    True if the row was written.

    One conditional UPDATE ("where it is NULL or old enough"), so two simultaneous requests cannot both write and nothing is read first.
    Does nothing for an unknown SteamID: this must never create a user.
    `now` is injectable for tests.
    """
    now = now or utcnow()
    stale = or_(User.last_seen.is_(None), User.last_seen <= now - LAST_SEEN_INTERVAL)
    result = cast(CursorResult, db.execute(update(User).where(User.steamid == steamid, stale).values(last_seen=now)))
    db.commit()
    return result.rowcount == 1


def find_inactive_users(db: Session, cutoff: datetime.datetime, limit: int) -> list[tuple[str, datetime.datetime]]:
    """(steamid, last_seen) of up to `limit` accounts last seen before `cutoff`, longest-inactive first.

    Rows without a `last_seen` are not included, see `count_unmeasured_users`.
    """
    rows = db.execute(select(User.steamid, User.last_seen).where(User.last_seen < cutoff).order_by(User.last_seen, User.steamid).limit(limit))
    return [(steamid, seen) for steamid, seen in rows if seen is not None]  # the WHERE already excludes NULL; this tells the type checker so


def get_last_seen(db: Session, steamid: str) -> datetime.datetime | None:
    """When this account was last seen; None if it has no such date or does not exist."""
    return db.scalar(select(User.last_seen).where(User.steamid == steamid))


def count_inactive_users(db: Session, cutoff: datetime.datetime) -> int:
    return db.scalar(select(func.count()).select_from(User).where(User.last_seen < cutoff)) or 0


def count_unmeasured_users(db: Session) -> int:
    """Accounts with no `last_seen` at all.
    The purge never touches them (unknown is not inactive); they get a date at their next visit."""
    return db.scalar(select(func.count()).select_from(User).where(User.last_seen.is_(None))) or 0


def delete_user_if_inactive(db: Session, steamid: str, cutoff: datetime.datetime) -> int | None:
    """`delete_user`, but only if the account is STILL inactive: its owner may have come back since the list was made.
    None if it was not deleted for that or any other reason.

    The check and the delete are two statements, so a visit in the few milliseconds between them could still lose the account;
    the window is that small and the previous check (the list itself) is what makes it matter at all.
    Everything else about deleting is in `delete_user`.
    """
    last_seen = get_last_seen(db, steamid)
    if last_seen is None or last_seen >= cutoff:
        db.rollback()  # end the read transaction; nothing was changed
        return None
    return delete_user(db, steamid)


def ensure_account_id(db: Session, steamid: str) -> str | None:
    """Give the user an account ID (app/account/account_id.py) if they do not have one yet, and return it in readable form.
    An existing ID is returned as it is and never replaced.
    Returns None for an unknown SteamID.
    Raises InvalidToken if the stored value cannot be decrypted with the current key (see account_id.decrypt).

    Called at every sign-in and whenever the index page is shown
    (which is how a session that was already open when the column was added gets its ID without signing in again),
    so the common case, an ID that exists, is one cheap SELECT.
    The write is a conditional UPDATE ("only where still NULL"), the same pattern as claim_sync:
    two sign-ins of a brand-new user at the same moment cannot overwrite each other's ID, which would leave the first one shown to the person wrong.
    Does nothing for an unknown SteamID: this must never create a user.
    """
    token = db.scalar(select(User.account_id_encrypted).where(User.steamid == steamid))
    if token is None:
        stmt = (
            update(User)
            .where(User.steamid == steamid, User.account_id_encrypted.is_(None))
            .values(account_id_encrypted=account_id.encrypt(account_id.new_account_id()))
        )
        db.execute(stmt)
        db.commit()
        # Read it back instead of using what we just wrote: if another request won the race, its ID is the one that is stored.
        token = db.scalar(select(User.account_id_encrypted).where(User.steamid == steamid))
    return account_id.decrypt(token) if token else None


def get_account_id(db: Session, steamid: str) -> str | None:
    """The user's account ID in readable form, or None if there is no such user or none was issued yet.
    Raises InvalidToken if the stored value cannot be decrypted with the current key (see account_id.decrypt)."""
    token = db.scalar(select(User.account_id_encrypted).where(User.steamid == steamid))
    return account_id.decrypt(token) if token else None


def find_steamid_by_account_id(db: Session, typed: str) -> str | None:
    """The SteamID of the user whose account ID is `typed` (any case, with or without hyphens), or None if nobody has it.

    A stored token is random, so the database cannot be asked "which row has this ID";
    every token is decrypted and compared instead.
    That is linear in the number of users, which is fine for the rare, manual deletion request this serves, and keeps the stored form a plain Fernet token.
    If it ever has to be fast, add a keyed hash (HMAC) column to search on instead.
    Raises InvalidToken on a token the current key cannot read, rather than answering "not found": with a wrong key *every* ID would look unknown.
    """
    rows = db.execute(select(User.steamid, User.account_id_encrypted)).yield_per(500)
    for steamid, token in rows:
        if token is None:  # no ID issued yet (signed up before account IDs, and has not signed in since)
            continue
        if account_id.matches(account_id.decrypt(token), typed):
            return steamid
    return None


def set_persona_name(db: Session, steamid: str, name: str) -> None:
    """Store the user's current Steam display name (display only, see User.persona_name)."""
    user = get_or_create_user(db, steamid)
    user.persona_name = name
    db.commit()


def get_last_synced_at(db: Session, steamid: str) -> datetime.datetime | None:
    """When the library was last fetched from Steam (naive UTC); None if never, or if there is no such user."""
    return db.scalar(select(User.last_synced_at).where(User.steamid == steamid))


def get_owned_appids(db: Session, steamid: str) -> list[int]:
    """Every visible game the user owns, as Steam appids only: all the wallpaper builder needs (no names, no sorting, no flags).
    Hidden games are not on the wallpaper."""
    return list(db.scalars(select(UserGame.appid).where(UserGame.steamid == steamid, UserGame.hidden.is_(False))))


def set_use_wallpaper(db: Session, steamid: str, value: bool) -> bool:
    """Choose the person's wallpaper (True) or the default background (False).
    True if the user exists.

    The answer matters to the caller that has just written a wallpaper file: False means the account was deleted meanwhile, so the file must go too.
    Never creates a user.
    """
    result = cast(CursorResult, db.execute(update(User).where(User.steamid == steamid).values(use_wallpaper=value)))
    db.commit()
    return result.rowcount == 1


def get_persona_name(db: Session, steamid: str) -> str | None:
    user = db.get(User, steamid)
    return user.persona_name if user else None


# Rows per INSERT statement.
# A multi-row INSERT is far faster than one statement per game, but SQLite before 3.32 allows only 999 bound variables per statement.
# The widest insert here is UserGame (6 columns), so 150 rows = 900 variables stays under that limit even on old SQLite builds.
# PostgreSQL has no such limit; there the same size is just a sensible batch.
_UPSERT_CHUNK = 150

T = TypeVar("T")


def _chunks(items: Sequence[T], size: int) -> Iterator[Sequence[T]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _dialect_insert(db: Session):
    """Return the `insert()` constructor of the connected database's dialect.

    `INSERT ... ON CONFLICT` is not part of generic SQL, so SQLAlchemy exposes it per dialect.
    Both SQLite (dev, tests) and PostgreSQL (prod) speak the same syntax, which is why one code path serves both.
    """
    name = db.get_bind().dialect.name
    if name == "postgresql":
        return postgresql.insert
    if name == "sqlite":
        return sqlite.insert
    raise NotImplementedError(f"Bulk upsert is only implemented for SQLite and PostgreSQL, not {name!r}")


def utcnow() -> datetime.datetime:
    """Current UTC time as a *naive* datetime.

    The DateTime columns are timezone-naive, and SQLite drops tzinfo on read anyway, so mixing aware and naive values would raise on comparison.
    Using naive-UTC everywhere for the sync timestamps keeps both databases behaving the same.
    """
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def upsert_owned_games(db: Session, steamid: str, owned_games: list[SteamGame]) -> None:
    """Sync a user's fetched Steam library into the DB.

    Safe to call repeatedly: existing Game rows and UserGame flags (included_in_random, completed, hidden) are left untouched.
    This only ever ADDS; the other half of a sync (hiding what Steam no longer lists) is `sync_library`.
    Only games not seen before for this user get a new UserGame row with defaults.

    Implemented as two bulk `INSERT ... ON CONFLICT` statements per chunk instead of a SELECT + INSERT per game:
    for a 2,000-game library that is ~30 statements instead of ~4,000 round trips,
    which matters far more over a network to PostgreSQL than it did on a local SQLite file.
    Everything runs in one transaction, so a failure part-way leaves the library as it was.
    """
    # Steam shouldn't repeat an appid,
    # but a duplicate inside one multi-row INSERT is an error in PostgreSQL ("ON CONFLICT DO UPDATE command cannot affect row a second time"),
    # so collapse duplicates first.
    # The last name wins.
    names = {owned.appid: owned.name for owned in owned_games}
    if not names:
        return

    insert = _dialect_insert(db)
    rows = list(names.items())

    for chunk in _chunks(rows, _UPSERT_CHUNK):
        stmt = insert(Game).values([{"appid": appid, "name": name} for appid, name in chunk])
        # Steam occasionally renames a game (rare, but happens); keep it current.
        # The WHERE skips rewriting identical rows, which is nearly all of them on a re-sync and would otherwise bloat PostgreSQL with dead tuples for nothing.
        stmt = stmt.on_conflict_do_update(
            index_elements=["appid"],
            set_={"name": stmt.excluded.name},
            where=Game.name != stmt.excluded.name,
        )
        db.execute(stmt)

    now = utcnow()
    for chunk in _chunks(rows, _UPSERT_CHUNK):
        # Every column is given explicitly,
        # so the result never depends on how a particular SQLAlchemy/driver version applies Python-side defaults (the model's `default=`) to multi-row VALUES.
        stmt = insert(UserGame).values(
            [
                {"steamid": steamid, "appid": appid, "included_in_random": True, "completed": False, "hidden": False, "added_at": now}
                for appid, _name in chunk
            ]
        )
        # DO NOTHING is what keeps a re-sync from resetting the user's ticks and completed flags.
        db.execute(stmt.on_conflict_do_nothing(index_elements=["steamid", "appid"]))

    db.commit()


@dataclass(frozen=True)
class SyncResult:
    """What a library sync did, for the message the person is shown (see sync_library)."""

    # Games that were visible and are no longer listed by Steam, and so were hidden.
    hidden: int = 0
    # Why hiding was skipped, if it was: "empty" (Steam listed nothing) or "threshold" (it would have hidden implausibly many).
    # Nothing is hidden in either case; the new games were still added.
    skipped: str | None = None
    # Locked-in games among the hidden ones: each was a promise the person had made, and losing the game breaks it (see _break_locks).
    broken: int = 0


def sync_library(db: Session, steamid: str, owned_games: list[SteamGame], *, max_share: float, free_allowance: int) -> SyncResult:
    """Merge a fetched Steam library into the DB: add what is new (upsert_owned_games), hide what Steam no longer lists.

    A game that disappears from Steam (refunded, removed from the store, a family-share that ended) is hidden, not deleted:
    its flags survive, and the person can bring it back in the settings.
    Hiding is the dangerous half of a sync, because the Steam answer can be wrong in a way that looks valid (a half-empty list, a profile that turned private),
    so it is guarded twice, both times by doing nothing and saying so:
    - an empty answer hides nothing (a person's whole library vanishing is far more likely to be a Steam or privacy problem than a purge);
    - hiding more than max(`free_allowance`, `max_share` of the visible library) hides nothing either.
    The allowance exists so a small library can still lose a game or two without tripping the share (1 of 2 games is 50%).
    A sync never un-hides: a game the person hid on purpose stays hidden while Steam still lists it.
    A game the person is locked in with ("Lock me in") that Steam no longer lists counts as a BROKEN promise (SyncResult.broken):
    the only way to keep a promise is to complete the game.
    """
    upsert_owned_games(db, steamid, owned_games)
    listed = {owned.appid for owned in owned_games}
    if not listed:
        return SyncResult(skipped="empty")

    visible = set(db.scalars(select(UserGame.appid).where(UserGame.steamid == steamid, UserGame.hidden.is_(False))))
    gone = sorted(visible - listed)
    if not gone:
        return SyncResult()
    if len(gone) > max(free_allowance, math.floor(max_share * len(visible))):
        return SyncResult(skipped="threshold")

    broken = 0
    for chunk in _chunks(gone, _UPSERT_CHUNK):
        broken += _break_locks(db, steamid, chunk)
        # `locked_at=None` stays as a guard of the invariant "a hidden game is never locked", even though the line above already ended the locks it counted.
        db.execute(update(UserGame).where(UserGame.steamid == steamid, UserGame.appid.in_(chunk)).values(hidden=True, locked_at=None))
    db.commit()
    return SyncResult(hidden=len(gone), broken=broken)


@dataclass(frozen=True)
class SyncClaim:
    """Result of asking permission to fetch a user's library from Steam (see claim_sync)."""

    granted: bool
    # Seconds until the next fetch is allowed.
    # Only meaningful when not granted.
    retry_after: int = 0
    # What last_synced_at was before this claim, and what we wrote: lets release_sync_claim undo exactly our own claim.
    previous: datetime.datetime | None = None
    stamp: datetime.datetime | None = None


def _claim_timestamp(
    db: Session, steamid: str, column: InstrumentedAttribute[datetime.datetime | None], cooldown_seconds: int, now: datetime.datetime | None
) -> SyncClaim:
    """The atomic "may this person call Steam now?" check behind claim_sync, for the timestamp column `column` of `users`.

    The check and the write are ONE conditional UPDATE ("set the column to now where it is NULL or old enough"),
    so two simultaneous requests - a double-click, two tabs, two worker processes - cannot both win: the database lets exactly one UPDATE match.
    A read-then-write version of this would let both through.
    """
    now = now or utcnow()
    user = get_or_create_user(db, steamid)
    previous = getattr(user, column.key)

    threshold = now - datetime.timedelta(seconds=cooldown_seconds)
    stmt = update(User).where(User.steamid == steamid, or_(column.is_(None), column <= threshold)).values({column.key: now})
    result = cast(CursorResult, db.execute(stmt))
    db.commit()
    if result.rowcount == 1:
        return SyncClaim(granted=True, previous=previous, stamp=now)

    db.refresh(user)  # the Core UPDATE above bypassed the identity map; read what the winning request wrote
    last = getattr(user, column.key)
    remaining = (last + datetime.timedelta(seconds=cooldown_seconds) - now).total_seconds() if last else 1
    return SyncClaim(granted=False, retry_after=max(1, math.ceil(remaining)))


def _release_timestamp(db: Session, steamid: str, column: InstrumentedAttribute[datetime.datetime | None], claim: SyncClaim) -> None:
    """Compare-and-set on our own timestamp: put `claim.previous` back only if the column still holds our `claim.stamp`.
    If some other request claimed in the meantime, this does nothing and leaves their claim alone."""
    if not claim.granted:
        return
    db.execute(update(User).where(User.steamid == steamid, column == claim.stamp).values({column.key: claim.previous}))
    db.commit()


def claim_sync(
    db: Session, steamid: str, cooldown_seconds: int, now: datetime.datetime | None = None
) -> SyncClaim:
    """Atomically decide whether this user may fetch their library from Steam now, and if so record it (`last_synced_at`; see _claim_timestamp).

    The timestamp is written *before* Steam is called, so the slot is taken even if the request is slow.
    If the fetch then fails because Steam is down, call release_sync_claim so the user isn't locked out of retrying by an outage that wasn't their doing.
    `now` is injectable for tests.
    """
    return _claim_timestamp(db, steamid, User.last_synced_at, cooldown_seconds, now)


def release_sync_claim(db: Session, steamid: str, claim: SyncClaim) -> None:
    """Give back a granted library claim after a failed fetch, so the user can retry immediately (see _release_timestamp)."""
    _release_timestamp(db, steamid, User.last_synced_at, claim)


def get_user_games(db: Session, steamid: str, *, included_only: bool = False, folder_ids: Collection[int] | None = None) -> list[Game]:
    """The user's visible games, optionally only the random pool (`included_only`) and/or only the games of some of their folders (`folder_ids`).

    `folder_ids` is a union: a game that is in ANY of the folders is kept.
    None means "no folder filter", while an empty collection means "no folders", so no games.
    An id that is not the user's raises FolderError("not_found"), the same answer a folder view gives (someone else's folder never reads as an empty one).
    """
    stmt = select(Game).join(UserGame).where(UserGame.steamid == steamid, UserGame.hidden.is_(False))
    if included_only:
        # The random pool: ticked, not completed AND not locked in.
        # "Completed" wins over the tick, so a finished game leaves the pool without losing its tick (un-complete it and it is back where it was).
        # Completed games still count for everything else, the wallpaper included.
        # A game the person locked themselves in with ("Lock me in") is already chosen, so it is not offered again until the promise ends; its tick is kept too.
        stmt = stmt.where(UserGame.included_in_random.is_(True), UserGame.completed.is_(False), UserGame.locked_at.is_(None))
    if folder_ids is not None:
        wanted = set(folder_ids)
        owned = db.scalar(select(func.count(Folder.id)).where(Folder.steamid == steamid, Folder.id.in_(wanted))) or 0
        if owned != len(wanted):
            raise FolderError("not_found")
        in_those_folders = select(FolderGame.appid).where(FolderGame.steamid == steamid, FolderGame.folder_id.in_(wanted))
        stmt = stmt.where(UserGame.appid.in_(in_those_folders))
    return list(db.scalars(stmt))


def get_user_library(db: Session, steamid: str) -> list[tuple[Game, bool]]:
    """Return every visible game the user owns as (Game, included_in_random) pairs, sorted by name for display.
    Hidden games are left out (see get_hidden_games).

    Sorted in Python with casefold() rather than ORDER BY lower(name):
    SQLite's lower() only handles ASCII, so non-Latin titles (Cyrillic, CJK) would sort inconsistently between SQLite and Postgres.
    """
    stmt = select(Game, UserGame.included_in_random).join(UserGame).where(UserGame.steamid == steamid, UserGame.hidden.is_(False))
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
    """How many of the user's visible games are currently in the random pool (ticked, not completed, not locked in)."""
    stmt = select(func.count()).select_from(UserGame).where(
        UserGame.steamid == steamid,
        UserGame.included_in_random.is_(True),
        UserGame.completed.is_(False),
        UserGame.locked_at.is_(None),
        UserGame.hidden.is_(False),
    )
    return db.scalar(stmt) or 0


def get_completed_appids(db: Session, steamid: str) -> set[int]:
    """Appids of the user's visible games marked completed (the library list shows them differently)."""
    stmt = select(UserGame.appid).where(UserGame.steamid == steamid, UserGame.completed.is_(True), UserGame.hidden.is_(False))
    return set(db.scalars(stmt))


#: How many games a person can be locked in with at once ("Lock me in").
#: While that many are locked, the library's random pick refuses.
#: One constant on purpose: raising it is the whole change (the page reads it from here).
MAX_LOCKED_GAMES = 1


class LockError(Exception):
    """A lock-in request that cannot be done. `code` says why: `not_found` (not a game the person can see), `completed`, `already_locked` or `lock_full`."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class LockedGame(NamedTuple):
    appid: int
    name: str


def get_locked_games(db: Session, steamid: str) -> list[LockedGame]:
    """The games this person is locked in with, oldest promise first (hidden ones are never locked: hiding breaks the promise and ends the lock)."""
    rows = db.execute(
        select(Game.appid, Game.name)
        .join(UserGame, UserGame.appid == Game.appid)
        .where(UserGame.steamid == steamid, UserGame.locked_at.is_not(None))
        .order_by(UserGame.locked_at, Game.appid)
    ).all()
    return [LockedGame(row.appid, row.name) for row in rows]


def get_promises(db: Session, steamid: str) -> tuple[int, int]:
    """(kept, broken): how many promises were kept, and how many were given up."""
    row = db.execute(select(User.promises_kept, User.promises_broken).where(User.steamid == steamid)).one_or_none()
    return (row.promises_kept, row.promises_broken) if row else (0, 0)


def lock_in(db: Session, steamid: str, appid: int, now: datetime.datetime | None = None) -> None:
    """Lock the person in with this game. Raises LockError.

    One UPDATE decides everything, including the limit: it only matches a game that is theirs, visible, not completed and not locked,
    while fewer than MAX_LOCKED_GAMES of their games are locked, so two requests at the same moment cannot both win the last place.
    When nothing matches, the reason is read afterwards (only to name it for the page).
    """
    already = select(func.count()).select_from(UserGame).where(UserGame.steamid == steamid, UserGame.locked_at.is_not(None)).scalar_subquery()
    stmt = (
        update(UserGame)
        .where(
            UserGame.steamid == steamid,
            UserGame.appid == appid,
            UserGame.hidden.is_(False),
            UserGame.completed.is_(False),
            UserGame.locked_at.is_(None),
            already < MAX_LOCKED_GAMES,
        )
        .values(locked_at=now or utcnow())
    )
    if cast(CursorResult, db.execute(stmt)).rowcount == 1:
        db.commit()
        return
    db.rollback()
    row = db.execute(select(UserGame.hidden, UserGame.completed, UserGame.locked_at).where(UserGame.steamid == steamid, UserGame.appid == appid)).one_or_none()
    if row is None or row.hidden:
        raise LockError("not_found")
    if row.completed:
        raise LockError("completed")
    raise LockError("already_locked" if row.locked_at is not None else "lock_full")


def break_lock(db: Session, steamid: str, appid: int) -> bool:
    """Give up on a locked game ("break the promise"): the lock ends and `promises_broken` goes up.
    False if the game was not locked."""
    stmt = update(UserGame).where(UserGame.steamid == steamid, UserGame.appid == appid, UserGame.locked_at.is_not(None)).values(locked_at=None)
    if cast(CursorResult, db.execute(stmt)).rowcount != 1:
        db.rollback()
        return False
    db.execute(update(User).where(User.steamid == steamid).values(promises_broken=User.promises_broken + 1))
    db.commit()
    return True


def _break_locks(db: Session, steamid: str, appids: Collection[int]) -> int:
    """End the locks among `appids` and count each as a broken promise; returns how many there were. Does NOT commit.
    Used by every path that takes a locked game out of play without completing it (hiding it, Steam no longer listing it), so the rule is in one place:
    any violation is a broken promise, and only completing the game keeps it (release_kept).
    It runs inside the caller's transaction, so the lock, the tally and the hide succeed or fail together.
    """
    if not appids:
        return 0
    locked = list(db.scalars(select(UserGame.appid).where(UserGame.steamid == steamid, UserGame.appid.in_(appids), UserGame.locked_at.is_not(None))))
    if not locked:
        return 0
    db.execute(update(UserGame).where(UserGame.steamid == steamid, UserGame.appid.in_(locked)).values(locked_at=None))
    db.execute(update(User).where(User.steamid == steamid).values(promises_broken=User.promises_broken + len(locked)))
    return len(locked)


def release_kept(db: Session, steamid: str, appids: Collection[int]) -> list[int]:
    """The games among `appids` that the person was locked in with: their lock ends and each counts as a promise kept.
    Returns their appids.
    Called when games are marked completed (routers/library.py), before the flag is set."""
    if not appids:
        return []
    locked = list(db.scalars(select(UserGame.appid).where(UserGame.steamid == steamid, UserGame.appid.in_(appids), UserGame.locked_at.is_not(None))))
    if not locked:
        return []
    # `kept_at` remembers that these completions were promises: taking one back later is a betrayal (take_back_kept).
    db.execute(update(UserGame).where(UserGame.steamid == steamid, UserGame.appid.in_(locked)).values(locked_at=None, kept_at=utcnow()))
    db.execute(update(User).where(User.steamid == steamid).values(promises_kept=User.promises_kept + len(locked)))
    db.commit()
    return sorted(locked)


def take_back_kept(db: Session, steamid: str, appids: Collection[int]) -> list[int]:
    """The games among `appids` that were completed as a kept promise (`user_games.kept_at`) and are now being un-completed; their mark is cleared. Returns their appids.
    Called by routers/library.py before the completion flag goes back, and only for games that are still completed: a promise that was kept and is now undone is the
    "Et tu, Brute?" achievement (achievements.service.dishonour).
    Clearing the mark means one betrayal per kept promise, and un-completing an ordinary game is just that.
    """
    if not appids:
        return []
    taken = list(
        db.scalars(
            select(UserGame.appid).where(
                UserGame.steamid == steamid, UserGame.appid.in_(appids), UserGame.kept_at.is_not(None), UserGame.completed.is_(True)
            )
        )
    )
    if not taken:
        return []
    db.execute(update(UserGame).where(UserGame.steamid == steamid, UserGame.appid.in_(taken)).values(kept_at=None))
    db.commit()
    return sorted(taken)


def set_completed(db: Session, steamid: str, appids: Collection[int], completed: bool) -> int:
    """Mark the given appids completed (or not), for this user only.
    Returns how many rows matched. Same safety as set_included/set_hidden.

    Only the `completed` flag changes: the tick is left alone, so un-completing a game puts it back in the pool exactly as it was.
    """
    if not appids:
        return 0
    stmt = update(UserGame).where(UserGame.steamid == steamid, UserGame.appid.in_(appids)).values(completed=completed)
    result = cast(CursorResult, db.execute(stmt))
    db.commit()
    return result.rowcount


def count_visible(db: Session, steamid: str) -> int:
    """How many games the user can see in the library (everything they own except the hidden ones)."""
    stmt = select(func.count()).select_from(UserGame).where(UserGame.steamid == steamid, UserGame.hidden.is_(False))
    return db.scalar(stmt) or 0


def set_hidden(db: Session, steamid: str, appids: Collection[int], hidden: bool) -> int:
    """Hide or un-hide the given appids, for this user only.
    Returns how many rows matched.

    Same safety as set_included: the steamid filter means appids the user does not own match nothing.
    Nothing else about the row changes, so a game that comes back keeps its tick and its completed flag.
    Hiding a game the person is locked in with breaks that promise (`promises_broken` +1, the lock ends):
    hiding is a way out, and only completing the game keeps a promise.
    Bringing the game back does not bring the lock back.
    """
    if not appids:
        return 0
    if hidden:
        _break_locks(db, steamid, appids)
    # A game that is hidden cannot be locked (the lock ended above, and was counted).
    values: dict[str, Any] = {"hidden": hidden, **({"locked_at": None} if hidden else {})}
    stmt = update(UserGame).where(UserGame.steamid == steamid, UserGame.appid.in_(appids)).values(**values)
    result = cast(CursorResult, db.execute(stmt))
    db.commit()
    return result.rowcount


def unhide_all(db: Session, steamid: str) -> int:
    """Bring back every hidden game of this user.
    Returns how many there were."""
    stmt = update(UserGame).where(UserGame.steamid == steamid, UserGame.hidden.is_(True)).values(hidden=False)
    result = cast(CursorResult, db.execute(stmt))
    db.commit()
    return result.rowcount


def get_hidden_games(db: Session, steamid: str) -> list[Game]:
    """The user's hidden games, sorted by name (casefold, for the same SQLite/PostgreSQL consistency as get_user_library)."""
    stmt = select(Game).join(UserGame).where(UserGame.steamid == steamid, UserGame.hidden.is_(True))
    return sorted(db.scalars(stmt), key=lambda game: game.name.casefold())


def delete_user(db: Session, steamid: str) -> int | None:
    """Delete the user and everything that is theirs.
    Returns how many games they had, or None if there was no such user.

    The user's rows only: `games` is shared by everyone and holds nothing personal, so it stays.
    There is no ON DELETE CASCADE on `user_games.steamid`, `user_sessions.steamid`, `folders.steamid`, `wishlist_games.steamid`,
    `user_achievements.steamid` or `user_achievement_steps.steamid`
    (the migrations never added one), so the children go first (achievements, wishlist, memberships, folders, games, sessions), then the user;
    PostgreSQL enforces that order. Both deletes are one transaction: all or nothing.
    Files are not this function's business (see app/account/delete.py for the wallpaper).
    """
    if db.get(User, steamid) is None:
        return None
    db.execute(delete(UserAchievementStep).where(UserAchievementStep.steamid == steamid))
    db.execute(delete(UserAchievement).where(UserAchievement.steamid == steamid))
    db.execute(delete(WishlistGame).where(WishlistGame.steamid == steamid))
    db.execute(delete(FolderGame).where(FolderGame.steamid == steamid))  # memberships point at `user_games` and `folders`, so they go before both
    db.execute(delete(Folder).where(Folder.steamid == steamid))
    removed = db.execute(delete(UserGame).where(UserGame.steamid == steamid))
    db.execute(delete(UserSession).where(UserSession.steamid == steamid))
    db.execute(delete(User).where(User.steamid == steamid))
    db.commit()
    return cast(CursorResult, removed).rowcount


# ---- folders (a person's own groups of games; models.Folder) ---------------------------------------------------------------------------

# Longest folder name, in characters.
# Long enough for "Games I want to finish before the sequel comes out", short enough to fit a button.
FOLDER_NAME_MAX = 40


class FolderInfo(NamedTuple):
    """A folder as the page needs it: plain values, not an ORM object.

    `run_db` closes the session before returning, and a commit expires an ORM object's values,
    so a `Folder` handed back from a function that committed could not be read by the router any more (DetachedInstanceError).
    `game_count` is the number of VISIBLE games in it (0 where it was not asked for; it is not called `count` because a tuple already has a method of that name).
    """

    id: int
    name: str
    game_count: int = 0


class FolderError(Exception):
    """A folder request that cannot be done.
    `code` says why, in one short word the router turns into an answer:
    `name_empty`, `name_too_long`, `name_invalid`, `name_taken`, `limit_reached` or `not_found`."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _clean_folder_name(name: str) -> str:
    """The name as it will be stored: spaces tidied (trimmed, runs of whitespace of any kind become one space), then checked.

    Characters that cannot be printed (control characters, among them the NUL that PostgreSQL refuses in text) are refused rather than silently dropped,
    so what is stored is exactly what the person sees.
    """
    cleaned = " ".join(name.split())
    if not cleaned:
        raise FolderError("name_empty")
    if len(cleaned) > FOLDER_NAME_MAX:
        raise FolderError("name_too_long")
    if not cleaned.isprintable():
        raise FolderError("name_invalid")
    return cleaned


def _get_folder(db: Session, steamid: str, folder_id: int) -> Folder | None:
    """The folder with this id, but only if it is this user's: someone else's id finds nothing, the same as an id that does not exist."""
    return db.scalars(select(Folder).where(Folder.id == folder_id, Folder.steamid == steamid)).first()


def _name_in_use(db: Session, steamid: str, cleaned: str, *, except_id: int | None = None) -> bool:
    """Whether another folder of this user already has this name (capital letters do not make a name different)."""
    stmt = select(Folder.name).where(Folder.steamid == steamid)
    if except_id is not None:
        stmt = stmt.where(Folder.id != except_id)
    return cleaned.casefold() in {other.casefold() for other in db.scalars(stmt)}


def create_folder(db: Session, steamid: str, name: str, *, max_folders: int) -> FolderInfo:
    """Make a folder for this user.
    Raises FolderError if the name is not usable, is taken (capital letters do not count as different) or the cap is reached."""
    cleaned = _clean_folder_name(name)
    if (db.scalar(select(func.count()).select_from(Folder).where(Folder.steamid == steamid)) or 0) >= max_folders:
        raise FolderError("limit_reached")
    if _name_in_use(db, steamid, cleaned):
        raise FolderError("name_taken")
    folder = Folder(steamid=steamid, name=cleaned)
    db.add(folder)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        # Two presses at once with the same name: the constraint caught the one the check above could not.
        # Say "taken" only if the name really is, so that any other integrity problem (a clashing id, say) is not shown to the person as a name they could simply change.
        if _name_in_use(db, steamid, cleaned):
            raise FolderError("name_taken") from None
        raise
    return FolderInfo(folder.id, folder.name)


def rename_folder(db: Session, steamid: str, folder_id: int, name: str) -> FolderInfo:
    """Rename one of this user's folders.
    Same name rules as create_folder; keeping the name (or changing only its capitals) is allowed."""
    cleaned = _clean_folder_name(name)
    folder = _get_folder(db, steamid, folder_id)
    if folder is None:
        raise FolderError("not_found")
    if _name_in_use(db, steamid, cleaned, except_id=folder_id):
        raise FolderError("name_taken")
    folder.name = cleaned
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if _name_in_use(db, steamid, cleaned, except_id=folder_id):
            raise FolderError("name_taken") from None
        raise
    return FolderInfo(folder.id, folder.name)


def delete_folder(db: Session, steamid: str, folder_id: int) -> bool:
    """Delete one of this user's folders and what is in it (the games stay in the library).
    False if there is no such folder.

    The memberships are deleted here as well as by the database's ON DELETE CASCADE, because SQLite only enforces that when asked to.
    """
    if _get_folder(db, steamid, folder_id) is None:
        return False
    db.execute(delete(FolderGame).where(FolderGame.folder_id == folder_id, FolderGame.steamid == steamid))
    db.execute(delete(Folder).where(Folder.id == folder_id, Folder.steamid == steamid))
    db.commit()
    return True


def get_folders(db: Session, steamid: str) -> list[FolderInfo]:
    """The user's folders with how many VISIBLE games are in each, sorted by name (casefold, like get_user_library).

    Hidden games are left out of the count because the person cannot see them in the folder either; they come back into it when unhidden.
    """
    rows = db.execute(
        select(FolderGame.folder_id, func.count())
        .join(UserGame, and_(UserGame.steamid == FolderGame.steamid, UserGame.appid == FolderGame.appid))
        .where(FolderGame.steamid == steamid, UserGame.hidden.is_(False))
        .group_by(FolderGame.folder_id)
    ).all()
    counts = {folder_id: count for folder_id, count in rows}
    folders = db.scalars(select(Folder).where(Folder.steamid == steamid))
    return sorted((FolderInfo(folder.id, folder.name, counts.get(folder.id, 0)) for folder in folders), key=lambda info: info.name.casefold())


def get_folder_games(db: Session, steamid: str, folder_id: int) -> list[Game] | None:
    """The visible games in one of this user's folders, sorted by name; None if there is no such folder (so "empty" and "not yours" are told apart).

    Nothing is committed here, so the returned `Game` objects keep their values after `run_db` closes the session.
    """
    if _get_folder(db, steamid, folder_id) is None:
        return None
    stmt = (
        select(Game)
        .join(FolderGame, FolderGame.appid == Game.appid)
        .join(UserGame, and_(UserGame.steamid == FolderGame.steamid, UserGame.appid == FolderGame.appid))
        .where(FolderGame.folder_id == folder_id, FolderGame.steamid == steamid, UserGame.hidden.is_(False))
    )
    return sorted(db.scalars(stmt), key=lambda game: game.name.casefold())


def get_games_in_folders(db: Session, steamid: str) -> set[int]:
    """Appids of the user's games that are in at least one folder.

    It feeds the folder button's "in a folder" look on every library row (one query for the whole list, not one per row).
    Hidden games are included, like in `get_game_folder_ids`: they keep their folders, and a row of theirs is not on the page anyway.
    """
    return set(db.scalars(select(FolderGame.appid).where(FolderGame.steamid == steamid).distinct()))


def get_game_folder_ids(db: Session, steamid: str, appid: int) -> list[int]:
    """The ids of this user's folders that hold this game, lowest first (empty if none, or if the user does not own the game).

    It is what the library row's folder picker needs to tick the folders a game is already in.
    Hidden games are answered like any other: a hidden game keeps its folders (docs/ARCHITECTURE.md, section 8).
    """
    return list(db.scalars(select(FolderGame.folder_id).where(FolderGame.steamid == steamid, FolderGame.appid == appid).order_by(FolderGame.folder_id)))


def set_folder_members(db: Session, steamid: str, folder_id: int, appids: Collection[int], member: bool) -> int:
    """Put the given games into one of this user's folders (`member=True`) or take them out. Returns how many changed.

    Raises FolderError("not_found") if the folder is not the user's.
    Adding is idempotent (a game already in the folder is not counted, and nothing fails) and only takes games the user owns:
    an appid they do not have is ignored, the same safety as set_included.
    A hidden game can be added too; it simply is not shown until it is unhidden.
    """
    if _get_folder(db, steamid, folder_id) is None:
        raise FolderError("not_found")
    if not appids:
        return 0
    if not member:
        result = cast(CursorResult, db.execute(delete(FolderGame).where(FolderGame.folder_id == folder_id, FolderGame.steamid == steamid, FolderGame.appid.in_(appids))))
        db.commit()
        return result.rowcount
    owned = set(db.scalars(select(UserGame.appid).where(UserGame.steamid == steamid, UserGame.appid.in_(appids))))
    already = set(db.scalars(select(FolderGame.appid).where(FolderGame.folder_id == folder_id, FolderGame.appid.in_(owned))))
    new = sorted(owned - already)
    if new:
        now = utcnow()
        stmt = _dialect_insert(db)(FolderGame).values([{"folder_id": folder_id, "appid": appid, "steamid": steamid, "added_at": now} for appid in new])
        # Two presses at once can both pass the check above; the second one finds the row there and adds nothing.
        db.execute(stmt.on_conflict_do_nothing(index_elements=["folder_id", "appid"]))
        db.commit()
    return len(new)


# ---- wishlist (games the person wants but does not own; models.WishlistGame) --------------------------------------------------------------


class WishlistItem(NamedTuple):
    """One row of the wishlist panel: the game, what the person's list says about it, and its last known price (None = none known)."""

    appid: int
    name: str
    priority: int
    date_added: datetime.datetime | None
    included_in_pick: bool
    price_usd_cents: int | None
    # The stored sale (None = not on sale as far as the last fetch knew); steam/pricing.py decides what is still true now.
    price_original_usd_cents: int | None = None
    price_discount_pct: int | None = None
    price_discount_ends_at: datetime.datetime | None = None
    # When Steam was last asked about the price (None = never); the page uses it to decide whether to ask again.
    price_fetched_at: datetime.datetime | None = None


@dataclass(frozen=True)
class WishlistSyncResult:
    """What a wishlist fetch did, for the answer the panel shows (see sync_wishlist)."""

    # Games now on the list.
    count: int
    # Games that were not on it before / that Steam no longer lists and so were dropped.
    added: int = 0
    removed: int = 0
    # True when Steam listed more than the cap and only the most recently added games were kept.
    truncated: bool = False


def limit_wishlist(entries: Sequence[WishlistEntry], cap: int) -> tuple[list[WishlistEntry], bool]:
    """The entries that fit under `cap` and whether some did not: the most recently added are kept, ties by app id.

    One app id counts once (the first entry wins, like Steam's own order).
    The epoch stands in for an unknown date, so a game with no date is the first to be cut.
    The result does not depend on the order Steam listed them in, and applying it twice changes nothing
    (the router uses it to decide which games to ask Steam about, and sync_wishlist uses it again on the same list).
    """
    unique: dict[int, WishlistEntry] = {}
    for entry in entries:
        unique.setdefault(entry.appid, entry)
    ranked = sorted(unique.values(), key=lambda entry: (entry.date_added or datetime.datetime(1970, 1, 1), entry.appid), reverse=True)
    kept = ranked[: max(0, cap)]
    return kept, len(ranked) > len(kept)


def _price_row(item: StoreItem, now: datetime.datetime) -> dict:
    """The `games` price columns for one game Steam answered about, keyed for a bulk UPDATE by primary key."""
    return {
        "appid": item.appid,
        "price_usd_cents": item.price_usd_cents,
        "price_original_usd_cents": item.price_original_usd_cents,
        "price_discount_pct": item.price_discount_pct,
        "price_discount_ends_at": item.price_discount_ends_at,
        "price_fetched_at": now,
    }


def sync_wishlist(db: Session, steamid: str, entries: Sequence[WishlistEntry], items: Sequence[StoreItem], *, cap: int) -> WishlistSyncResult:
    """Make this person's stored wishlist match what Steam just listed (`entries`), using `items` for the names and prices.

    A mirror of Steam's list: new games are added ticked, `priority` and `date_added` are refreshed, and a game Steam no longer lists is dropped
    (bought, or removed on Steam). The person's tick (`included_in_pick`) of a game that stays is never touched, so fetching again does not reset their choices.
    Nothing here reads `user_games`: hiding or un-hiding a library game cannot move a game on or off the wishlist (docs/ARCHITECTURE.md, section 8).
    An EMPTY list from Steam therefore empties the table. That is deliberate (the person may really have emptied their wishlist and there is no other way to clear it),
    and cheap to get wrong: the next fetch brings the games back, and the only thing lost is the ticks.

    More than `cap` entries: see limit_wishlist; `truncated` says so.
    Names go into the shared `games` table, like owned games' names: a game Steam names is stored under that name; one it does not name gets the placeholder "App <id>",
    which only ever fills a MISSING row and is replaced by the real name as soon as one is known. Prices are written for the games Steam answered for, even with None.
    All of it is one transaction, so a failure part-way leaves the old wishlist as it was.
    `users.wishlist_fetched_at` is stamped in that same transaction, so it only ever moves when the stored copy really matches Steam's list.
    """
    kept, truncated = limit_wishlist(entries, cap)
    info = {item.appid: item for item in items}
    now = utcnow()
    insert = _dialect_insert(db)

    named = [{"appid": entry.appid, "name": info[entry.appid].name} for entry in kept if entry.appid in info and info[entry.appid].name]
    named_ids = {row["appid"] for row in named}
    for chunk in _chunks(named, _UPSERT_CHUNK):
        stmt = insert(Game).values(list(chunk))
        stmt = stmt.on_conflict_do_update(index_elements=["appid"], set_={"name": stmt.excluded.name}, where=Game.name != stmt.excluded.name)
        db.execute(stmt)
    placeholders = [{"appid": entry.appid, "name": f"App {entry.appid}"} for entry in kept if entry.appid not in named_ids]
    for chunk in _chunks(placeholders, _UPSERT_CHUNK):
        db.execute(insert(Game).values(list(chunk)).on_conflict_do_nothing(index_elements=["appid"]))

    priced = [_price_row(info[entry.appid], now) for entry in kept if entry.appid in info]
    if priced:
        db.execute(update(Game), priced)  # ORM bulk UPDATE by primary key: one executemany

    existing = set(db.scalars(select(WishlistGame.appid).where(WishlistGame.steamid == steamid)))
    listed = {entry.appid for entry in kept}
    gone = sorted(existing - listed)
    for chunk in _chunks(gone, _UPSERT_CHUNK):
        db.execute(delete(WishlistGame).where(WishlistGame.steamid == steamid, WishlistGame.appid.in_(chunk)))

    rows = [
        {"steamid": steamid, "appid": entry.appid, "priority": entry.priority, "date_added": entry.date_added, "included_in_pick": True}
        for entry in kept
    ]
    for chunk in _chunks(rows, _UPSERT_CHUNK):
        stmt = insert(WishlistGame).values(list(chunk))
        # `included_in_pick` is not in `set_`: that is what keeps a re-fetch from resetting the person's ticks.
        # The WHERE skips rewriting identical rows, which is nearly all of them on a re-fetch (the same reason as in upsert_owned_games).
        stmt = stmt.on_conflict_do_update(
            index_elements=["steamid", "appid"],
            set_={"priority": stmt.excluded.priority, "date_added": stmt.excluded.date_added},
            where=or_(WishlistGame.priority != stmt.excluded.priority, WishlistGame.date_added.is_distinct_from(stmt.excluded.date_added)),
        )
        db.execute(stmt)
    db.execute(update(User).where(User.steamid == steamid).values(wishlist_fetched_at=now))
    db.commit()
    return WishlistSyncResult(count=len(kept), added=len(listed - existing), removed=len(gone), truncated=truncated)


def get_wishlist_games(db: Session, steamid: str) -> list[WishlistItem]:
    """The person's wishlist, sorted by name (casefold, then appid; Python's sort for the same reason as get_user_library)."""
    rows = db.execute(
        select(Game.appid, Game.name, WishlistGame.priority, WishlistGame.date_added, WishlistGame.included_in_pick, Game.price_usd_cents,
               Game.price_original_usd_cents, Game.price_discount_pct, Game.price_discount_ends_at, Game.price_fetched_at)
        .join(WishlistGame, WishlistGame.appid == Game.appid)
        .where(WishlistGame.steamid == steamid)
    ).all()
    return sorted((WishlistItem(*row) for row in rows), key=lambda item: (item.name.casefold(), item.appid))


def get_wishlist_fetched_at(db: Session, steamid: str) -> datetime.datetime | None:
    """When the wishlist was last fetched from Steam (naive UTC); None if never, or if there is no such user."""
    return db.scalar(select(User.wishlist_fetched_at).where(User.steamid == steamid))


@dataclass(frozen=True)
class PriceClaim:
    """The games one request has taken on to ask Steam about (see claim_stale_prices)."""

    # appid -> what `price_fetched_at` held before, for release_price_claim.
    previous: dict[int, datetime.datetime | None]
    stamp: datetime.datetime


def claim_stale_prices(db: Session, steamid: str, now: datetime.datetime | None = None) -> PriceClaim:
    """Take on the games of this person's wishlist whose price is due (steam/pricing.is_stale), by stamping them as asked.

    Stamped BEFORE Steam is called, with the age check inside the UPDATE, for the same reason as _claim_timestamp:
    two page loads (or two people who wishlisted the same game) cannot both win a row, so one game costs one question per PRICE_MAX_AGE however often the page is opened.
    That is why the throttle needs no column of its own and no per-person cooldown, and why it does not touch the one of "Fetch my games".
    """
    now = now or utcnow()
    wished = select(WishlistGame.appid).where(WishlistGame.steamid == steamid)
    due = or_(Game.price_fetched_at.is_(None), Game.price_fetched_at <= now - PRICE_MAX_AGE)
    before = {appid: fetched_at for appid, fetched_at in db.execute(select(Game.appid, Game.price_fetched_at).where(Game.appid.in_(wished), due))}
    claimed: dict[int, datetime.datetime | None] = {}
    for chunk in _chunks(sorted(before), _UPSERT_CHUNK):  # sorted: two claimers lock rows in the same order
        stmt = update(Game).where(Game.appid.in_(chunk), due).values(price_fetched_at=now).returning(Game.appid)
        for appid in db.scalars(stmt, execution_options={"synchronize_session": False}):
            claimed[appid] = before[appid]
    db.commit()
    return PriceClaim(previous=claimed, stamp=now)


def store_prices(db: Session, claim: PriceClaim, items: Sequence[StoreItem]) -> None:
    """Write Steam's answer for claimed games.
    A game Steam did not answer for keeps its old price and the claim's stamp, so it is not asked about again until it is due."""
    rows = [_price_row(item, claim.stamp) for item in items if item.appid in claim.previous]
    if rows:
        db.execute(update(Game), rows)
    db.commit()


def release_price_claim(db: Session, claim: PriceClaim) -> None:
    """After a failed call, put the old stamps back so the next page load tries again.
    Only where the stamp is still ours: a "Fetch my games" that ran meanwhile wrote newer prices, which stay."""
    db.rollback()  # the failure may have been a write of ours
    by_previous: dict[datetime.datetime | None, list[int]] = {}
    for appid, previous in claim.previous.items():
        by_previous.setdefault(previous, []).append(appid)
    for previous, appids in by_previous.items():
        for chunk in _chunks(appids, _UPSERT_CHUNK):
            stmt = update(Game).where(Game.appid.in_(chunk), Game.price_fetched_at == claim.stamp).values(price_fetched_at=previous)
            db.execute(stmt, execution_options={"synchronize_session": False})
    db.commit()


def set_wishlist_ticks(db: Session, steamid: str, appids: Collection[int], ticked: bool) -> int:
    """Tick or untick the given wishlist games (`included_in_pick`), for this person only. Returns how many rows matched.
    An appid that is not on their wishlist (or is on somebody else's) matches nothing, like set_included."""
    if not appids:
        return 0
    stmt = update(WishlistGame).where(WishlistGame.steamid == steamid, WishlistGame.appid.in_(appids)).values(included_in_pick=ticked)
    result = cast(CursorResult, db.execute(stmt))
    db.commit()
    return result.rowcount


def get_wishlist_pick_pool(db: Session, steamid: str) -> list[Game]:
    """The wishlist games that are ticked: the candidates for "Next I'm buying"."""
    stmt = select(Game).join(WishlistGame, WishlistGame.appid == Game.appid).where(WishlistGame.steamid == steamid, WishlistGame.included_in_pick.is_(True))
    return list(db.scalars(stmt))


def is_on_wishlist(db: Session, steamid: str, appid: int) -> bool:
    return db.scalar(select(func.count()).select_from(WishlistGame).where(WishlistGame.steamid == steamid, WishlistGame.appid == appid)) == 1


def owns_game(db: Session, steamid: str, appid: int) -> bool:
    """Whether the person's library holds the game at all, hidden or not: a hidden game is still one they own (a sync never un-hides it)."""
    return db.scalar(select(func.count()).select_from(UserGame).where(UserGame.steamid == steamid, UserGame.appid == appid)) == 1


def remove_from_wishlist(db: Session, steamid: str, appid: int) -> bool:
    """Drop one game from the person's stored wishlist (the "Bought" button). True if it was there. Steam's own wishlist cannot be changed from here."""
    result = cast(CursorResult, db.execute(delete(WishlistGame).where(WishlistGame.steamid == steamid, WishlistGame.appid == appid)))
    db.commit()
    return result.rowcount == 1


# ---- game details (the card): shared by everyone, nothing personal ------------------------------------------------------------------------


def get_game_name(db: Session, appid: int) -> str | None:
    return db.scalar(select(Game.name).where(Game.appid == appid))


def get_game_details(db: Session, appid: int) -> GameDetails | None:
    return db.get(GameDetails, appid)


class StoredFlags(NamedTuple):
    """A game's stored DoesTheDogDie copy:
    the counts as topic id -> (yes, no), and whether an item of theirs was found for the game at all (`ddd_item_id` is NULL when not).
    `item_id` is that item's id, which the card turns into a link to the game's page there, so a person can read the votes and comments themselves (None when unlisted)."""

    votes: dict[int, tuple[int, int]]
    listed: bool
    item_id: int | None = None


def get_content_flags(db: Session, appid: int, newer_than: datetime.datetime) -> StoredFlags | None:
    """The stored DoesTheDogDie copy of a game, or None when nothing is stored or the copy is older than `newer_than` (it must then be asked for again)."""
    rows = list(db.scalars(select(GameContentFlag).where(GameContentFlag.appid == appid)))
    if not rows or min(row.fetched_at for row in rows) < newer_than:
        return None
    item_ids = {row.ddd_item_id for row in rows}
    # The rows of a game are written together with one item id, so a set of one is the normal case; anything else is read as "unlisted" rather than guessed at.
    item_id = next(iter(item_ids)) if len(item_ids) == 1 else None
    return StoredFlags({row.topic_id: (row.yes, row.no) for row in rows}, listed=item_id is not None, item_id=item_id)


def save_content_flags(db: Session, appid: int, votes: dict[int, tuple[int, int]], item_id: int | None) -> None:
    """Replace a game's stored counts with a fresh copy, one row per topic, stamped now.
    The game's row in `games` must exist (the router checks the person has the game)."""
    now = utcnow()
    db.execute(delete(GameContentFlag).where(GameContentFlag.appid == appid))
    db.add_all(GameContentFlag(appid=appid, topic_id=topic_id, yes=yes, no=no, ddd_item_id=item_id, fetched_at=now) for topic_id, (yes, no) in votes.items())
    db.commit()


def count_stale_content_flags(db: Session, cutoff: datetime.datetime) -> int:
    """How many games have stored counts older than `cutoff` (rows are written together, so one old row means an old game)."""
    return db.scalar(select(func.count(func.distinct(GameContentFlag.appid))).where(GameContentFlag.fetched_at < cutoff)) or 0


def delete_stale_content_flags(db: Session, cutoff: datetime.datetime) -> int:
    """Delete every stored count older than `cutoff`; returns how many rows went."""
    result = cast(CursorResult, db.execute(delete(GameContentFlag).where(GameContentFlag.fetched_at < cutoff)))
    db.commit()
    return result.rowcount


def count_content_flag_games(db: Session, appid: int | None = None) -> int:
    """How many games have stored counts: all of them, or (with `appid`) 0 or 1."""
    query = select(func.count(func.distinct(GameContentFlag.appid)))
    if appid is not None:
        query = query.where(GameContentFlag.appid == appid)
    return db.scalar(query) or 0


def delete_content_flags(db: Session, appid: int | None = None) -> int:
    """Delete the stored counts of one game (`appid`) or of every game, so the next press of the button asks DoesTheDogDie.com again; returns how many rows went."""
    statement = delete(GameContentFlag)
    if appid is not None:
        statement = statement.where(GameContentFlag.appid == appid)
    result = cast(CursorResult, db.execute(statement))
    db.commit()
    return result.rowcount


def save_game_details(db: Session, details: StoreDetails, protondb_tier: str | None, store_page: dict[str, Any] | None = None) -> GameDetails:
    """Insert or replace the card data of one game, stamped now.
    The game's row in `games` must exist (the router checks the person has the game).

    `store_page` is None when the store website did not answer: what it said last time is kept then,
    because it refuses often enough (a rate limit) that one bad moment must not blank a score that was there."""
    row = db.get(GameDetails, details.appid) or GameDetails(appid=details.appid)
    row.short_description = details.short_description
    row.release_date = details.release_date
    row.windows, row.mac, row.linux = details.windows, details.mac, details.linux
    row.deck_category = details.deck_category
    row.protondb_tier = protondb_tier
    row.screenshots = list(details.screenshots)
    row.cover_paths = list(details.cover_paths)
    row.tag_ids = list(details.tag_ids)
    row.info = {
        "developers": list(details.developers),
        "publishers": list(details.publishers),
        "reviews": details.reviews,
        "players": details.players,
        "page": store_page if store_page is not None else (row.info or {}).get("page"),
    }
    row.fetched_at = utcnow()
    db.add(row)
    db.commit()
    db.refresh(row)  # a commit expires the row, and run_db detaches it: reload so the caller can still read it
    return row


def get_tag_names(db: Session, tag_ids: Collection[int]) -> dict[int, str]:
    """The stored names for the given tag ids; an id with no stored name is simply absent."""
    if not tag_ids:
        return {}
    return dict(db.execute(select(SteamTag.tagid, SteamTag.name).where(SteamTag.tagid.in_(tag_ids))).all())


def replace_tag_names(db: Session, names: dict[int, str]) -> None:
    """Make `steam_tags` equal to `names` (Steam's whole list, so a tag Steam dropped goes too)."""
    db.execute(delete(SteamTag))
    db.add_all(SteamTag(tagid=tagid, name=name) for tagid, name in names.items())
    db.commit()