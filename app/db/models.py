"""Persistence models.

Game.appid (Steam's own ID) is the primary key for games, not the name.
This is deliberate: remasters/remakes/reboots frequently share an identical display name (e.g. multiple "Modern Warfare" titles) but always have distinct Steam appids,
so keying on appid is what actually avoids conflating them.
`name` is stored for display only.
"""

import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, ForeignKeyConstraint, Integer, String, Text, UniqueConstraint
from sqlalchemy.sql import expression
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
    # The last time this account was used while signed in (naive UTC), refreshed at most once a day (crud.touch_last_seen): the date, not a visit log.
    # It exists for one purpose: deleting accounts that were abandoned (app/account/purge_inactive.py, privacy policy section 7).
    # New accounts start with their creation time.
    # NULL only on a row that arrived without it (a database moved by an old copy of the copy script);
    # the purge never deletes such a row, it reports them, because "unknown" must not read as "inactive".
    last_seen: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True, default=utcnow)

    # When this person FIRST ticked "I accept the Terms of Service and the Privacy Policy" at sign-in (naive UTC, crud.record_terms_acceptance).
    # It is the record that the agreement happened, and it is never overwritten: a later sign-in does not move it.
    # NULL for accounts made before the checkbox existed; they fill it in the next time they sign in (the box has to be ticked every time).
    terms_accepted_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)

    # Whether this person's own wallpaper (app/wallpaper/storage.py) is their page background instead of the default one.
    # Only a choice: the file itself is the truth about whether a wallpaper EXISTS, so there is no second copy of that fact to keep in step.
    # Switching it off keeps the file (it can still be downloaded or switched back on); creating a wallpaper switches it on.
    # Read on every page, in the same query as the sign-in (crud.get_session_state), because routers/wallpaper.py answers `/wallpaper.css` from it.
    use_wallpaper: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=expression.false())

    # Our own identifier for the account, shown only to its owner (while signed in) and asked for when someone requests deletion by hand.
    # It exists because a SteamID and a display name are both public, so on their own they prove nothing about who is asking.
    # Stored as a Fernet token, never as plain text (see app/account/account_id.py); the token is random per encryption, so it cannot be searched in SQL.
    # NULL = not issued yet: it is issued at the user's next sign-in (crud.ensure_account_id), which is also how users from before this column get one.
    account_id_encrypted: Mapped[str | None] = mapped_column(String, nullable=True)

    # When the stored wishlist last matched Steam's list (naive UTC, written by crud.sync_wishlist in the same transaction as the list); NULL = never fetched.
    # Not a cooldown: the one cooldown for "Fetch my games" (library and wishlist together) is `last_synced_at`.
    # It is the only way to tell "never fetched" (the panel invites a first fetch) from "fetched, and the wishlist is empty" (the panel says so),
    # because an empty list is the same table state in both cases.
    wishlist_fetched_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)

    # The "Lock me in" tally (crud.lock_in): how many times a game this person locked themselves in with was then marked completed, and how many times they gave up.
    # Only counts, no list of which games: a game that is locked right now is `user_games.locked_at`.
    promises_kept: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    promises_broken: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # How many times the person pressed "Fetch my games" while its cooldown was still running and was told to wait (app/achievements: "Yes, I'm special").
    # A bare count, like the two above; it is never reset.
    cooldown_hits: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    games: Mapped[list["UserGame"]] = relationship(back_populates="user")
    # No relationship to `UserSession` on purpose: sessions are read and written through crud functions that never need the User,
    # and `crud.delete_user` removes them explicitly (there is no ON DELETE CASCADE, see its docstring).


class Game(Base):
    __tablename__ = "games"

    appid: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    # The store price in US cents, as Steam's `GetItems` last answered for the US store (see steam/client.get_store_items);
    # NULL = no price known (free, not for sale, not released, or never asked).
    # Only wishlist fetches write it, so a game nobody wishlisted has none.
    # One fixed country on purpose: the table is shared by everyone, so a price in each reader's own currency would need a row per country.
    # It is a hint of what the game costs, not a quote: it is as old as `price_fetched_at` says.
    price_usd_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # When Steam was last asked about this price (naive UTC); NULL = never.
    # Stamped by a wishlist fetch and by the refresh on page open (crud.claim_stale_prices), the latter BEFORE the answer arrives,
    # so it is also what keeps two page loads from asking about the same game twice.
    price_fetched_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    # The sale, when Steam reported one with the price (`original_price_in_cents`, `discount_pct`, `active_discounts[].discount_end_date`;
    # all three are absent for a game that is not discounted, recorded by scripts/probe_prices.py).
    # `price_usd_cents` is already the SALE price then.
    # They are stored so that the page can tell a sale from a normal price and can stop showing a sale that has ended since the fetch (steam/pricing.py).
    # All NULL = not on sale as far as we know.
    # Same fixed country and the same age (`price_fetched_at`) as `price_usd_cents`.
    price_original_usd_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    price_discount_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Naive UTC. NULL with a percent set = Steam gave no end date, so the sale is shown until the next fetch replaces it.
    price_discount_ends_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)


class GameDetails(Base):
    """What the game card shows about a game, shared by everyone like `games` and holding nothing personal.

    One row per game, written the first time anyone opens that game's card and refreshed when older than `routers/game_details.DETAILS_MAX_AGE_DAYS`.
    Everything comes from Steam's `GetItems` (steam/client.get_store_details), except two best-effort extras:
    `protondb_tier`, ProtonDB's own summary (NULL means "ProtonDB has no report or could not be asked", never "does not work"),
    and `info["page"]`, from the store website's `appdetails` (steam/client.get_store_page).
    Nothing here is a link: a store or database address is built from the app id when the card opens (docs/ARCHITECTURE.md, section 9),
    and screenshot entries are paths on Valve's image host, not addresses.
    """

    __tablename__ = "game_details"

    appid: Mapped[int] = mapped_column(ForeignKey("games.appid"), primary_key=True)
    # Valve's short blurb, plain text as Steam sends it (it may carry entities such as `&quot;`, which the page shows through textContent, never as HTML).
    short_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Steam's release date (naive UTC, from the seconds Steam sends); NULL when Steam gives none (unreleased, hidden).
    release_date: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    # Which platforms have a build. Steam sends a flag only when it is true, so "absent" is stored as False.
    windows: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=expression.false())
    mac: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=expression.false())
    linux: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=expression.false())
    # Valve's Steam Deck rating: 3 verified, 2 playable, 1 unsupported, 0 unknown (1 is presumed, the recorded answers only held 0, 2 and 3). NULL = Steam did not say.
    deck_category: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # ProtonDB's current tier word (platinum, gold, silver, bronze, borked, pending); see steam/client.PROTONDB_TIERS.
    protondb_tier: Mapped[str | None] = mapped_column(String, nullable=True)
    # Paths of the store screenshots on Valve's image host, in Steam's order (a list of strings).
    screenshots: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    # Paths of the cover images Steam names for the game, best first (a list of strings, usually empty for games whose images sit at the old fixed address).
    # Needed because newer games keep them in a hash-named folder that no fixed address reaches. See steam/client.COVER_ASSET_KEYS.
    cover_paths: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    # Steam tag ids, most-voted first, cut to `steam/client.TAGS_PER_GAME`. Names come from `steam_tags`.
    tag_ids: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list)
    # The facts under the card's title, one object because they are only ever read and replaced together and none is queried on:
    # {"developers": [str], "publishers": [str], "reviews": {"label", "count", "percent"} | null, "players": {"single", "multi"} | null,
    #  "page": {"metacritic", "metacritic_url", "dlc_count", "dlc": [{"appid", "name"}], "dlc_of", "dlc_of_appid", "pegi"} | null
    #  (null: appdetails has never answered for this game)}.
    # NULL: a row from before the column.
    info: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    fetched_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class GameContentFlag(Base):
    """What DoesTheDogDie.com's users reported about one topic (spiders, snakes, ...) in one game: the vote counts, shared by everyone, nothing personal.

    Written only when a person presses the card's "check" button, and kept at most `doesthedogdie.logic.FLAGS_MAX_AGE_DAYS`
    (their terms ask for a refresh at least every 30 days; `python -m app.doesthedogdie.purge_stale` deletes older rows).
    One row per checked game and topic of `logic.ALL_TOPIC_IDS`; a game that could not be matched to an item there is stored as rows of 0 and 0 with a NULL `ddd_item_id`,
    so "we looked and found nothing" is not asked again at every press.
    It holds counts and an item id, not their text or a link: the page builds the link to their site from the game's name, and the credit sits on the card.
    """

    __tablename__ = "game_content_flags"

    appid: Mapped[int] = mapped_column(ForeignKey("games.appid"), primary_key=True)
    # DoesTheDogDie's topic id (for example 165 is spiders; the list is in `doesthedogdie.logic`).
    topic_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Votes for "yes, it is in the game" and "no, it is not" (their `yesSum` / `noSum`). Never read as certainty: see logic.badge_state.
    yes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    no: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Their id of the matched item, NULL when no item was matched.
    ddd_item_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fetched_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class SteamTag(Base):
    """The name of a Steam tag id, from `IStoreService/GetTagList` (one request returns all of them).
    Shared and not personal, refreshed when an id is missing."""

    __tablename__ = "steam_tags"

    tagid: Mapped[int] = mapped_column(Integer, primary_key=True)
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
    # Two states, never a deletion: a hidden game stays in the table with every flag it had, and is only left out of everything the person sees
    # (the library list, the random pool, the wallpaper).
    # It is hidden either by the person (the "Hide" button) or by a sync that no longer finds it in the Steam library (refunded, removed, a profile that went private).
    # Only the person brings it back (settings -> "Hidden games"),
    # so a sync never un-hides anything: that is what keeps a deliberate "hide" from being undone by the next fetch.
    hidden: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=expression.false())
    # "Lock me in": when the person promised to finish this game before picking another (naive UTC); NULL = not locked.
    # While at least `crud.MAX_LOCKED_GAMES` rows are locked, the library's random pick refuses (routers/pages.py).
    # It ends by "Completed" (a kept promise), "break the promise", or by hiding the game (neither counted); see crud.lock_in.
    locked_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    # When this game was completed WHILE the person was locked in with it (a kept promise, crud.release_kept); NULL otherwise.
    # It exists for one rule: taking that completion back is the "Et tu, Brute?" achievement (crud.take_back_kept), and the lock itself is gone by then,
    # so nothing else remembers that the completion was a promise.
    # Cleared when it has been used. Games completed before this column existed have none.
    kept_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)

    added_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow)

    user: Mapped["User"] = relationship(back_populates="games")
    game: Mapped["Game"] = relationship()


class Folder(Base):
    """One of a person's own named groups of games ("custom folder"), for example "Co-op with friends" or "Short games".

    Private to the person: filtered by `steamid` in every query, like everything else per user.
    A game can be in several folders, and folders do not change the random pool: they are for finding and grouping games, not for picking.
    The name is kept exactly as typed, with its spaces tidied (crud._clean_folder_name);
    two folders of one person cannot share a name (the constraint stops an exact repeat, crud.create_folder also refuses one that differs only by capital letters).
    The cap per person is `Settings.max_folders_per_user`.
    """

    __tablename__ = "folders"
    __table_args__ = (UniqueConstraint("steamid", "name", name="uq_folders_steamid_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    steamid: Mapped[str] = mapped_column(ForeignKey("users.steamid"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow)


class FolderGame(Base):
    """A game's membership in a folder.

    Points at the person's own `user_games` row (steamid + appid), not at the shared `games` row, so a folder can only ever hold a game its owner has,
    and the database says so by itself on PostgreSQL.
    Hiding a game changes nothing here: `user_games.hidden` is a flag on that row, and a hidden game keeps its folders.
    The folder views simply skip hidden games, and bringing the game back shows it in the same folders again (docs/ARCHITECTURE.md, section 8).
    Removing a folder removes its memberships (ON DELETE CASCADE);
    SQLite does not enforce that unless asked to, so crud.delete_folder and crud.delete_user also delete them explicitly.
    """

    __tablename__ = "folder_games"
    __table_args__ = (ForeignKeyConstraint(["steamid", "appid"], ["user_games.steamid", "user_games.appid"]),)

    folder_id: Mapped[int] = mapped_column(ForeignKey("folders.id", ondelete="CASCADE"), primary_key=True)
    appid: Mapped[int] = mapped_column(Integer, primary_key=True)
    # The owner, repeated here because the foreign key to `user_games` needs it, and so that every query can filter by it directly.
    steamid: Mapped[str] = mapped_column(String, nullable=False, index=True)
    added_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow)


class WishlistGame(Base):
    """A game on a person's Steam wishlist, as of their last wishlist fetch.

    These are games the person does NOT own, so the row points at the shared `games` table (name, price) and not at `user_games`.
    Nothing here is ever hidden: there is no per-game hide and no hide-the-whole-wishlist switch (docs/ARCHITECTURE.md, section 8).
    The list is a mirror of Steam's: a fetch adds what is new, updates `priority` and `date_added`, and drops what Steam no longer lists (bought, or removed on Steam).
    The one thing that is the person's own is `included_in_pick`, which a fetch never resets.
    Hiding or un-hiding a game in the library does not touch this table, so a game's place on the wishlist survives it.
    The cap per person is `Settings.max_wishlist_per_user`.
    """

    __tablename__ = "wishlist_games"

    steamid: Mapped[str] = mapped_column(ForeignKey("users.steamid"), primary_key=True)
    appid: Mapped[int] = mapped_column(ForeignKey("games.appid"), primary_key=True)
    # Steam's own number for the order the person gave on Steam (0 when they never ordered it).
    # Stored because it comes for free; the panel lists alphabetically and does not use it yet.
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # When the person put the game on their Steam wishlist (naive UTC, converted from Steam's seconds); NULL if Steam gave no usable value.
    date_added: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)
    # The tick in the wishlist panel: whether the game is a candidate for "Next I'm buying".
    # New games start ticked, like `user_games.included_in_random`.
    included_in_pick: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=expression.true())


class UserAchievement(Base):
    """An achievement a person has earned: one row per (person, family), holding the highest step reached (app/achievements/catalogue.py).

    `tier` only ever goes UP (service.award): that is what "permanent" means, the number behind a badge (games in the library, say) can fall and the badge stays.
    `earned_at` is when the CURRENT step was reached, and `seen_at` when the person was shown the notice for it; a new step clears `seen_at` again,
    so a badge that grew is announced once more. NULL `seen_at` is "not announced yet".
    The `key` is the family's key in the catalogue; a key the catalogue no longer knows is ignored when reading, never deleted.
    No ON DELETE CASCADE, like the other child tables: `crud.delete_user` removes these rows first.
    """

    __tablename__ = "user_achievements"

    steamid: Mapped[str] = mapped_column(ForeignKey("users.steamid"), primary_key=True)
    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    tier: Mapped[int] = mapped_column(Integer, nullable=False)
    earned_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    seen_at: Mapped[datetime.datetime | None] = mapped_column(DateTime, nullable=True)


class UserAchievementStep(Base):
    """When each step of an achievement was reached: one row per (person, family, step), written by service.award next to the `user_achievements` row.

    `user_achievements` keeps only the highest step (and its date), which is enough for "what do I own".
    This table is what lets the page show a person the EARLIER steps of a badge too, with the day each was reached:
    steps reached in one go (a first visit with a big library) share one timestamp, which is true.
    Rows are only ever added.
    Same ownership rules as `user_achievements`: no cascade, `crud.delete_user` removes them first.
    """

    __tablename__ = "user_achievement_steps"

    steamid: Mapped[str] = mapped_column(ForeignKey("users.steamid"), primary_key=True)
    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    tier: Mapped[int] = mapped_column(Integer, primary_key=True)
    earned_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class UserSession(Base):
    """One sign-in on one browser or device: what the "Active sessions" list on the settings page shows.

    The login cookie carries this row's `id` (key "sid", see routers/common.py), and the cookie is accepted only while the row exists.
    Deleting the row is therefore how a device is signed out, which a signed cookie alone cannot do: one row for one device,
    all of the user's rows for "Log out other devices".
    These rows are the ONLY server-side login state: there is no separate per-user counter to keep in step with them.

    Deliberately small: no IP address and no raw User-Agent string, only a short label made from the latter (app/account/device_label.py).
    The privacy policy lists exactly these columns (tests/api/test_legal.py fails if they drift).
    Rows are removed on sign-out, on "sign out everywhere", when the same user signs in again after they expired, and with the account (`crud.delete_user`).
    """

    __tablename__ = "user_sessions"

    # A random, unguessable token (`secrets.token_urlsafe`); it is useless without the cookie's signature, but it is still not shown to anyone but the owner.
    id: Mapped[str] = mapped_column(String, primary_key=True)
    steamid: Mapped[str] = mapped_column(ForeignKey("users.steamid"), nullable=False, index=True)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, default=utcnow)
    # Refreshed at most once a day (crud.touch_session), like `User.last_seen`: a date, not a visit log.
    # Never NULL, so "no row found" is the only way to be missing.
    last_used: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    # "Firefox on Linux" and the like; a guess made from the browser's own claim, so treat it as a hint for recognising your devices, not as a fact.
    device: Mapped[str] = mapped_column(String, nullable=False)