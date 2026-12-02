"""The content-warning rules: name matching, the vote thresholds and the summary of the three badges (app/doesthedogdie/logic.py).
Pure, no network."""

import pytest

from app.doesthedogdie import logic
from app.doesthedogdie.logic import ABSENT, DISPUTED, NO_DATA, REPORTED


def hit(item_id: int, name: str, year: int | None = 2020, kind: int = 17) -> dict:
    return {"id": item_id, "name": name, "releaseYear": year, "itemTypeId": kind, "itemTypeName": "Video Game"}


@pytest.mark.parametrize("left, right", [
    ("Assassin's Creed® Chronicles: China", "Assassins Creed Chronicles China"),
    ("Hollow  Knight", "hollow knight"),
    ("Tom & Jerry", "Tom and Jerry"),
    ("Pokémon", "Pokemon"),
    ("DOOM™", "doom"),
])
def test_names_that_differ_only_in_case_accents_marks_or_punctuation_are_the_same(left, right):
    assert logic.normalise(left) == logic.normalise(right)


def test_different_names_stay_different():
    assert logic.normalise("Portal") != logic.normalise("Portal 2")
    assert logic.normalise("") == ""


def test_the_exact_game_is_picked_and_the_film_of_the_same_name_is_not():
    hits = [hit(1, "Grounded", 2020, kind=1), hit(2, "Grounded", 2020)]

    assert logic.pick_item(hits, "Grounded", 2022) == 2  # the film is type 1, and 2020 is within three years of 2022


def test_a_year_more_than_three_apart_is_no_match():
    assert logic.pick_item([hit(2, "Grounded", 2018)], "Grounded", 2022) is None
    assert logic.pick_item([hit(2, "Grounded", 2019)], "Grounded", 2022) == 2  # exactly three: still the same game


def test_a_name_that_only_contains_ours_is_no_match():
    assert logic.pick_item([hit(5, "Portal 2: Sixense Perceptual Pack", 2011)], "Portal 2", 2011) is None
    assert logic.pick_item([hit(5, "Portal", 2007)], "Portal 2", 2011) is None


def test_a_clearly_nearer_year_wins_but_a_tie_is_no_match():
    assert logic.pick_item([hit(1, "Doom", 1993), hit(2, "Doom", 2016)], "Doom", 2016) == 2
    assert logic.pick_item([hit(1, "Doom", 2015), hit(2, "Doom", 2017)], "Doom", 2016) is None


def test_without_a_year_on_either_side_one_candidate_is_used_but_two_are_not_guessed():
    assert logic.pick_item([hit(1, "Doom", None)], "Doom", 2016) == 1
    assert logic.pick_item([hit(1, "Doom", 2016)], "Doom", None) == 1
    assert logic.pick_item([hit(1, "Doom", None), hit(2, "Doom", None)], "Doom", None) is None


def test_the_same_item_listed_twice_is_still_one_candidate():
    assert logic.pick_item([hit(3, "Doom", 2016), hit(3, "Doom", 2016)], "Doom", 2016) == 3


def test_a_year_given_as_text_is_understood_and_junk_hits_are_skipped():
    hits = ["nonsense", None, {"id": "x", "name": "Doom"}, {**hit(4, "Doom"), "releaseYear": "2016"}, {**hit(6, "Doom"), "name": 7}]

    assert logic.pick_item(hits, "Doom", 2016) == 4
    assert logic.pick_item([], "Doom", 2016) is None
    assert logic.pick_item([hit(1, "Doom")], "", 2016) is None


@pytest.mark.parametrize("yes, no, state", [
    (0, 0, NO_DATA), (2, 0, NO_DATA), (1, 1, NO_DATA),  # under three votes says nothing, even when they all agree
    (3, 0, REPORTED), (3, 1, REPORTED),  # 75% exactly is reported
    (2, 1, DISPUTED), (5, 4, DISPUTED), (2, 2, DISPUTED),
    (1, 3, ABSENT), (0, 3, ABSENT),  # 25% exactly is absent
    (2, 5, DISPUTED),  # 28.6%: above the absent line
])
def test_vote_counts_become_the_four_states(yes, no, state):
    assert logic.badge_state(yes, no) == state


def test_the_states_never_say_safe_or_confirmed():
    assert {REPORTED, ABSENT, DISPUTED, NO_DATA} == {"reported", "absent", "disputed", "nodata"}


def test_votes_are_read_per_topic_and_missing_topics_are_zero():
    stats = [{"topicId": 165, "yesSum": 9, "noSum": 1}, {"topicId": 999, "yesSum": 50, "noSum": 0}, {"topicId": 214, "yesSum": -1, "noSum": 4}, "junk", {"topicId": 213, "yesSum": True, "noSum": 2}]

    votes = logic.votes_by_topic(stats)

    assert votes[165] == logic.TopicVotes(9, 1)
    assert 999 not in votes  # a topic we do not show is not kept
    assert votes[214] == logic.TopicVotes(0, 0)  # a negative count is junk, not a vote
    assert votes[213] == logic.TopicVotes(0, 0) and votes[332] == logic.TopicVotes(0, 0)
    assert set(logic.votes_by_topic(None)) == set(logic.ALL_TOPIC_IDS)


def test_other_adds_bugs_and_crocodiles_before_judging():
    rows = {165: (10, 0), 214: (0, 9), 213: (2, 0), 332: (1, 1)}

    summary = logic.summarise(rows)

    assert summary["spiders"] == {"state": REPORTED, "yes": 10, "no": 0}
    assert summary["snakes"] == {"state": ABSENT, "yes": 0, "no": 9}
    assert summary["other"] == {"state": REPORTED, "yes": 3, "no": 1}  # 3 of 4 votes, summed over both topics
    assert logic.summarise({})["spiders"]["state"] == NO_DATA
    assert list(summary) == ["spiders", "snakes", "other"]
