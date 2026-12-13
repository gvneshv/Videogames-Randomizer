"""What a stored price means right now.

A price is stored when the wishlist is fetched (models.Game.price_usd_cents and the sale columns beside it) and shown whenever the page is opened, possibly days later.
In between, a sale can END: the stored "$7.49 (-50%)" is then simply wrong, and nothing on our side runs at that moment.
Steam tells us when each sale ends, so the page can do the arithmetic the owner asked for:
once the end has passed it shows the regular price instead, without asking Steam again.
What this cannot know is a sale that STARTED after the last fetch, or a price Steam changed for another reason;
for those the page asks Steam again once a stored price is older than PRICE_MAX_AGE (routers/wishlist.py, docs/ARCHITECTURE.md, section 8).

Pure functions, no I/O, `now` is passed in (naive UTC, like every datetime in the database), so they are tested without a clock.
"""

import datetime
from typing import NamedTuple


# How old a stored price may get before opening the wishlist asks Steam again.
# Short enough that a sale which started today shows the same day, long enough that reloading the page costs Steam nothing.
PRICE_MAX_AGE = datetime.timedelta(hours=6)


def is_stale(fetched_at: datetime.datetime | None, now: datetime.datetime) -> bool:
    """Whether a price asked about at `fetched_at` (None = never) is due to be asked again.
    crud.claim_stale_prices applies the same rule in SQL; the two are pinned to each other by tests."""
    return fetched_at is None or fetched_at <= now - PRICE_MAX_AGE


class EffectivePrice(NamedTuple):
    """The price to show: `cents` (None = no price), and when a sale is still running, the regular price and the percent off."""

    cents: int | None
    original_cents: int | None = None
    discount_pct: int | None = None


def effective_price(
    final_cents: int | None,
    original_cents: int | None,
    discount_pct: int | None,
    ends_at: datetime.datetime | None,
    now: datetime.datetime,
) -> EffectivePrice:
    """The stored price as it stands at `now`.

    - No sale stored: the stored price, as it is.
    - A sale with no end date: shown as stored (Steam gave no end; the next fetch corrects it).
    - A sale whose end is in the future: shown as stored, with its regular price and percent.
    - A sale that has ended (`now` is at or after the end): the REGULAR price, and no sale.
    Incomplete sale data (a percent without the original price, say) is treated as no sale, so the plain stored price is shown rather than a half-true badge.
    """
    if final_cents is None:
        return EffectivePrice(None)
    if original_cents is None or discount_pct is None:
        return EffectivePrice(final_cents)
    if ends_at is not None and now >= ends_at:
        return EffectivePrice(original_cents)
    return EffectivePrice(final_cents, original_cents, discount_pct)
