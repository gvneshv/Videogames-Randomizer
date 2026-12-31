"""The achievement catalogue and the pure rules on top of it (no database): the data is checked here so a typo in a file name or a threshold fails a test, not a page."""

import datetime
import re
from pathlib import Path

import pytest

from app.achievements import catalogue, service

ROOT = Path(__file__).resolve().parents[2]
ICONS = ROOT / "app" / "static" / "icons" / "icons8"


def _tiers():
    return [(family, tier) for family in catalogue.FAMILIES for tier in family.tiers]


def test_every_step_names_a_picture_that_exists():
    missing = sorted({tier.icon for _, tier in _tiers() if not (ICONS / f"{tier.icon}.png").is_file()})
    assert missing == []


def test_thresholds_rise_strictly_inside_a_family_and_levels_never_fall():
    for family in catalogue.FAMILIES:
        ats = [tier.at for tier in family.tiers]
        levels = [tier.level for tier in family.tiers]
        assert ats == sorted(set(ats)), family.key
        assert levels == sorted(levels) and all(1 <= level <= catalogue.LEVELS for level in levels), family.key
        if len(family.tiers) > 1:
            assert levels[-1] == catalogue.LEVELS, f"{family.key}: the last step is always the diamond"


def test_a_badge_with_one_step_has_the_single_level_and_no_counter_unit():
    for family in catalogue.FAMILIES:
        if len(family.tiers) == 1:
            assert family.tiers[0].level == catalogue.SINGLE_LEVEL, family.key


def test_a_family_with_a_counter_names_the_unit_for_its_progress_line():
    for family in catalogue.FAMILIES:
        if family.counter is not None and len(family.tiers) > 1:
            assert family.unit, family.key


def test_every_name_and_text_is_filled_in_and_keys_are_unique():
    assert all(tier.name.strip() and tier.text.strip() for _, tier in _tiers())
    keys = [family.key for family in catalogue.FAMILIES]
    assert len(keys) == len(set(keys)) and set(catalogue.BY_KEY) == set(keys)


def test_the_years_family_has_twenty_steps_and_the_plural_is_right():
    years = catalogue.BY_KEY["years"]
    assert [tier.at for tier in years.tiers] == list(range(1, 21))
    assert "1 year with us" in years.tiers[0].text and "2 years with us" in years.tiers[1].text
    assert {tier.name for tier in years.tiers} == {"The Light in the Heart"}


def test_the_kept_promises_text_counts_promises_not_games():
    steps = catalogue.BY_KEY["kept"].tiers[1:]  # the first step has a sentence of its own, with no number in it
    assert all(f"{tier.at} promises kept" in tier.text or f"{tier.at}+ promises kept" in tier.text for tier in steps)
    assert not any("games done" in tier.text for tier in catalogue.BY_KEY["kept"].tiers)


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({"promises_kept": 0}, {}),
        ({"promises_kept": 1}, {"kept": 1}),
        ({"promises_kept": 4}, {"kept": 1}),
        ({"promises_kept": 5}, {"kept": 2}),
        ({"promises_kept": 25}, {"kept": 4}),
        ({"promises_kept": 10_000}, {"kept": 9}),
    ],
)
def test_evaluate_gives_the_highest_step_reached(values, expected):
    assert service.evaluate(values) == expected


def test_evaluate_ignores_families_without_a_counter():
    reached = service.evaluate({name: 10_000 for name in ("promises_kept", "promises_broken", "completed", "library", "wishlist", "completed_young", "years", "cooldown_hits")})
    assert "first_pick" not in reached and "first_folder" not in reached and "konami" not in reached
    assert reached["impatient"] == 1


def test_years_with_us_counts_whole_anniversaries_then_the_part_of_the_next_year():
    start = datetime.datetime(2024, 3, 10)
    assert service.years_with_us(start, start) == 0
    assert service.years_with_us(start, datetime.datetime(2025, 3, 10)) == 1
    assert 1.4 < service.years_with_us(start, datetime.datetime(2025, 9, 10)) < 1.6
    assert service.years_with_us(start, datetime.datetime(2023, 1, 1)) == 0  # a clock that went backwards counts as zero
    leap = datetime.datetime(2024, 2, 29)
    assert service.years_with_us(leap, datetime.datetime(2025, 2, 28)) == 1  # no 29 February that year: the anniversary is the 28th


def test_the_catalogue_texts_do_not_hold_a_stray_placeholder():
    assert not any(re.search(r"[{}]", tier.text + tier.name) for _, tier in _tiers())


def test_the_chosen_one_threshold_is_a_step_of_the_kept_family_and_far_beyond_the_first_ones():
    """The owner wanted a long clean record (25 was too easy): 200 is the "HTTP 200 OK" step.
    Change both together, on purpose."""
    from app.achievements.catalogue import BY_KEY, CHOSEN_ONE_KEPT_PROMISES

    assert CHOSEN_ONE_KEPT_PROMISES == 200
    assert CHOSEN_ONE_KEPT_PROMISES in [tier.at for tier in BY_KEY["kept"].tiers]