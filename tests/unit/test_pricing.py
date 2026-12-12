"""steam/pricing.py: what a stored price means at a given moment (a sale that ended must not keep showing)."""

import datetime

from app.steam.pricing import EffectivePrice, effective_price

NOW = datetime.datetime(2026, 12, 12, 12, 0)
LATER = NOW + datetime.timedelta(days=1)
EARLIER = NOW - datetime.timedelta(days=1)


def test_no_price_stays_no_price():
    assert effective_price(None, 1499, 50, LATER, NOW) == EffectivePrice(None)


def test_a_plain_price_is_shown_as_stored():
    assert effective_price(5999, None, None, None, NOW) == EffectivePrice(5999)


def test_a_running_sale_keeps_its_price_the_regular_price_and_the_percent():
    assert effective_price(749, 1499, 50, LATER, NOW) == EffectivePrice(749, 1499, 50)


def test_a_sale_with_no_end_date_is_shown_until_the_next_fetch_replaces_it():
    assert effective_price(749, 1499, 50, None, NOW) == EffectivePrice(749, 1499, 50)


def test_a_sale_that_has_ended_shows_the_regular_price_and_no_sale():
    assert effective_price(749, 1499, 50, EARLIER, NOW) == EffectivePrice(1499)


def test_the_moment_a_sale_ends_it_is_over():
    assert effective_price(749, 1499, 50, NOW, NOW) == EffectivePrice(1499)  # `>=`, not `>`: at the end time the old price is already gone


def test_half_a_sale_is_no_sale():
    assert effective_price(749, None, 50, LATER, NOW) == EffectivePrice(749)
    assert effective_price(749, 1499, None, LATER, NOW) == EffectivePrice(749)
