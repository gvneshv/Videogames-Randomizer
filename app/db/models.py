"""Persistence models.

Game.appid (Steam's own ID) is the primary key for games, not the name.
This is deliberate: remasters/remakes/reboots frequently share an identical display name (e.g. multiple "Modern Warfare" titles) but always have distinct Steam appids,
so keying on appid is what actually avoids conflating them.
`name` is stored for display only.
"""

import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


def utcnow() -> datetime.datetime:
    """Current UTC time as a *naive* datetime, for the `created_at` / `added_at` defaults below.

    The DateTime columns are timezone-naive (`TIMESTAMP WITHOUT TIME ZONE` on PostgreSQL) and hold UTC by convention.
    The default must therefore be naive too: PostgreSQL silently converts a timezone-aware value into the *session's* time zone before dropping the offset,
    so an aware UTC default was stored shifted by the server's UTC offset whenever the server was not set to UTC
    (seen when the app's code ran against a server set to Europe/Kyiv: `created_at` came back 3 hours ahead).
    SQLite drops the offset without converting, which is why this stayed invisible while SQLite was the only database.
    Same rule and same value as `crud.utcnow()`, which cannot be imported here because crud imports this module.
    """
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


class User(Base):
    __tablename__ = "users"

    # SteamID64 is already a globally unique natural key; no need for a separate surrogate ID.
    steamid: Mapped[str] = mapped_column(String, primary_key=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow)
    # The account's public display name, for the "Logged in as ..." line.
    # Display only: never used as an identifier, because people can change it at any time.
    # NULL until first fetched (set at login and on every library refresh).
    persona_name: Mapped[str | None] = mapped_column(String, nullable=True)
    # When this user's library fetch last started (naive UTC, see crud.claim_sync); NULL = never fetched.
    # It is both the cooldown timestamp and the guard against double-clicks: it is set *before* calling Steam.
    last_synced_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    # Login cookies carry the value this had when they were issued, and are rejected once it has moved on.
    # Raising it (crud.bump_session_version) therefore signs the user out everywhere at once, which a signed cookie alone cannot do.
    # Only ever increases.
    # `server_default` fills existing rows when the column is added to a live table.
    session_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # The last time this account was used while signed in (naive UTC), refreshed at most once a day (crud.touch_last_seen): the date, not a visit log.
    # It exists for one purpose: deleting accounts that were abandoned (app/account/purge_inactive.py, privacy policy section 7).
    # New accounts start with their creation time.
    # NULL only on a row that arrived without it (a database moved by an old copy of the copy script);
    # the purge never deletes such a row, it reports them, because "unknown" must not read as "inactive".
    last_seen: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True, default=utcnow)

    # Our own identifier for the account, shown only to its owner (while signed in) and asked for when someone requests deletion by hand.
    # It exists because a SteamID and a display name are both public, so on their own they prove nothing about who is asking.
    # Stored as a Fernet token, never as plain text (see app/account/account_id.py); the token is random per encryption, so it cannot be searched in SQL.
    # NULL = not issued yet: it is issued at the user's next sign-in (crud.ensure_account_id), which is also how users from before this column get one.
    account_id_encrypted: Mapped[str | None] = mapped_column(String, nullable=True)

    games: Mapped[list["UserGame"]] = relationship(back_populates="user")


class Game(Base):
    __tablename__ = "games"

    appid: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)


class UserGame(Base):
    """A game owned by a specific user, with that user's own flags on it."""

    __tablename__ = "user_games"

    steamid: Mapped[str] = mapped_column(ForeignKey("users.steamid"), primary_key=True)
    appid: Mapped[int] = mapped_column(ForeignKey("games.appid"), primary_key=True)

    # Both default True/False and are intentionally NOT reset when a user's library is re-synced (see crud.upsert_owned_games) -
    # only newly-seen games get these defaults;
    # existing rows keep whatever the user set.
    included_in_random: Mapped[bool] = mapped_column(Boolean, default=True)
    completed: Mapped[bool] = mapped_column(Boolean, default=False)

    added_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow)

    user: Mapped["User"] = relationship(back_populates="games")
    game: Mapped["Game"] = relationship()