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

    assert logic.pick_items(hits, "Grounded", 2022) == [2]  # the film is type 1, and 2020 is within the tolerance of 2022


def test_roman_numerals_and_apostrophes_do_not_hide_a_game():
    """Baldur's Gate 3 is "Baldur's Gate III" on one of DoesTheDogDie's duplicate pages and has a typographic apostrophe on another."""
    hits = [hit(787613, "Baldur’s Gate 3", 2023), hit(951931, "Baldur's Gate III", 2020)]

    assert logic.pick_items(hits, "Baldur's Gate 3", 2023) == [787613, 951931]  # nearest year first
    assert logic.normalise("Final Fantasy VII") == "final fantasy 7" and logic.normalise("Mortal Kombat X") == "mortal kombat x"  # a lone X stays a letter


def test_a_year_more_than_ten_apart_is_no_match():
    assert logic.pick_items([hit(2, "Grounded", 2011)], "Grounded", 2022) == []
    assert logic.pick_items([hit(2, "Grounded", 2012)], "Grounded", 2022) == [2]  # exactly ten: still the same game (a game released in seasons, like The Long Dark: 2017 to 2026)
    assert logic.pick_items([hit(30, "Prey", 2006), hit(31, "Prey", 2017)], "Prey", 2017) == [31]  # the two Preys are 11 years apart, so each keeps its own page
    assert logic.pick_items([hit(40, "Resident Evil 4", 2005)], "Resident Evil 4", 2023) == []
    assert logic.pick_items([hit(20466, "Subnautica", 2014)], "Subnautica", 2018) == [20466]  # early access, as recorded 2026-12-08


def test_a_remaster_never_stands_in_for_the_reboot_that_shares_its_base_name():
    """Call of Duty: Modern Warfare Remastered (2016) remasters CoD 4 (2007); "Call of Duty: Modern Warfare" is the 2019 reboot."""
    remaster = hit(10, "Call of Duty: Modern Warfare Remastered", 2016)
    reboot = hit(11, "Call of Duty: Modern Warfare", 2019)

    assert logic.pick_items([remaster, reboot], "Call of Duty: Modern Warfare", 2019) == [11]  # the exact name wins, the remaster is not added
    assert logic.pick_items([remaster, reboot], "Call of Duty: Modern Warfare Remastered", 2016) == [10]
    assert logic.pick_items([remaster], "Call of Duty: Modern Warfare", 2019) == []  # no page for the reboot: unlisted, not the remaster's votes
    assert logic.pick_items([hit(12, "Call of Duty: Modern Warfare 2", 2009), hit(13, "Call of Duty: Modern Warfare II", 2022)], "Call of Duty: Modern Warfare II", 2022) == [13]


def test_a_remake_is_found_under_its_own_name_and_the_old_game_is_not_taken_for_it():
    """Steam calls the 2023 game "Resident Evil 4"; DoesTheDogDie has "Resident Evil 4" (2005), "Resident Evil 4 Remake" (2023) and a TV show."""
    hits = [hit(1813707, "Resident Evil 4", 2023, kind=16), hit(15175, "Resident Evil 4", 2005), hit(943978, "Resident Evil 4 Remake", 2023)]

    assert logic.pick_items(hits, "Resident Evil 4", 2023) == [943978]
    assert logic.pick_items(hits, "Resident Evil 4", 2005) == [15175]
    assert logic.pick_items([hit(1, "Portal 2 Remastered", 2011)], "Portal 2", 2011) == [1]
    assert logic.pick_items([hit(1, "Remake", 2011)], "Remake", 2011) == [1]  # the word alone is a name
    assert logic.pick_items([hit(1, "Portal 2 Remastered", 2012)], "Portal 2", 2011) == [1]  # a year apart: the same release
    assert logic.pick_items([hit(1, "Portal 2 Remastered", 2013)], "Portal 2", 2011) == []  # two apart: another game
    assert logic.pick_items([hit(1, "Portal 2 Remastered", None)], "Portal 2", 2011) == []  # no year, no way to tell
    assert logic.pick_items([hit(1, "Dead Space", 2023)], "Dead Space Remake", 2023) == [1]  # the other way round: Steam has the suffix
    assert logic.pick_items([hit(1, "Portal Remake Edition", 2011)], "Portal Edition", 2011) == []  # only a trailing word is ignored


@pytest.mark.parametrize(
    "name, expected",
    [
        ("The Elder Scrolls V: Skyrim Special Edition", "The Elder Scrolls V: Skyrim"),  # the owner's own example
        ("Fallout 4: Game of the Year Edition", "Fallout 4"),  # the whole phrase goes, not just "Year Edition"
        ("The Witcher 3: Wild Hunt \u2013 Game of the Year Edition", "The Witcher 3: Wild Hunt"),
        ("Borderlands 2 (Game of the Year Edition)", "Borderlands 2"),  # brackets go with it
        ("Borderlands GOTY", "Borderlands"),  # no "Edition" at all
        ("Borderlands: GOTY Edition", "Borderlands"),
        ("Divinity: Original Sin 2 - Definitive Edition", "Divinity: Original Sin 2"),
        ("Dishonored: Digital Deluxe Edition", "Dishonored"),
        ("Mass Effect\u2122 Legendary Edition", "Mass Effect\u2122"),
        ("Skyrim Special Edition: Anniversary", "Skyrim: Anniversary"),  # no stray space left in front of the colon
    ],
)
def test_the_edition_part_of_a_store_name_is_removed(name, expected):
    assert logic.without_edition(name) == expected


@pytest.mark.parametrize("name", ["Grounded", "Hades", "Edition", "GOTY", "Editions of War", "Gotye"])
def test_a_name_with_no_edition_part_or_nothing_left_has_no_shorter_name(name):
    """Only the word "Edition" and "GOTY" as whole words count; a name that would be empty without them gives nothing to search for."""
    assert logic.without_edition(name) is None


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Call of Duty\u00ae: Modern Warfare\u00ae", "Call of Duty: Modern Warfare"),
        ("Assassin's Creed\u2122 Chronicles: China", "Assassin's Creed Chronicles: China"),  # the apostrophe is part of the name and stays
        ("Mass Effect\u2122 Legendary Edition", "Mass Effect Legendary Edition"),
        ("Prey (2006)", "Prey"),
        ("Prey  ( 2017 )  ", "Prey"),
        ("Doom\u00a9 (1993) Classic", "Doom Classic"),
        ("Grounded", "Grounded"),
        ("Fallout (Beta)", "Fallout (Beta)"),  # a bracket that is not a year stays
        ("Blade Runner (12345)", "Blade Runner (12345)"),  # five digits are not a year
        ("1917 (2019)", "1917"),  # a year in the name itself stays
    ],
)
def test_signs_and_a_year_in_brackets_are_removed_before_the_name_is_asked_for(name, expected):
    assert logic.searchable_name(name) == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("The Dark Pictures Anthology: Man of Medan", "Man of Medan"),
        ("the dark pictures anthology - little hope", "little hope"),
        ("The Dark Pictures Anthology: House of Ashes", "House of Ashes"),
    ],
)
def test_a_listed_series_prefix_is_removed(name, expected):
    assert logic.without_series_prefix(name) == expected


@pytest.mark.parametrize("name", ["Call of Duty: Modern Warfare", "Man of Medan", "The Dark Pictures Anthology", "The Dark Pictures Anthology: ", "Dark Pictures: Man of Medan"])
def test_a_name_without_a_listed_prefix_or_with_nothing_after_it_is_left_alone(name):
    """Only the series in `SERIES_PREFIXES` go: the part before a colon is usually the game's real name."""
    assert logic.without_series_prefix(name) is None


def test_the_alternative_names_come_edition_first_then_without_the_prefix():
    assert logic.alternative_names("The Dark Pictures Anthology: Man of Medan") == ["Man of Medan"]
    assert logic.alternative_names("The Dark Pictures Anthology: Little Hope - Deluxe Edition") == ["The Dark Pictures Anthology: Little Hope", "Little Hope"]
    assert logic.alternative_names("Skyrim Special Edition") == ["Skyrim"]
    assert logic.alternative_names("Grounded") == []


def test_the_sequels_of_a_game_are_not_taken_for_it():
    """"Call of Duty Modern Warfare" is asked for; the same words with a 2 or a roman III after them are other games, whatever their year."""
    hits = [
        hit(1, "Call of Duty Modern Warfare", 2019),
        hit(2, "Call of Duty Modern Warfare 2", 2022),
        hit(3, "Call of Duty Modern Warfare 3", 2023),
        hit(4, "Call of Duty Modern Warfare II", 2022),
        hit(5, "Call of Duty Modern Warfare III", 2023),
        hit(6, "Call of Duty Modern Warfare Remastered", 2016),
    ]

    assert logic.pick_items(hits, logic.searchable_name("Call of Duty\u00ae: Modern Warfare\u00ae"), 2023) == [1]  # 2019 against 2023: inside the ten years


def test_the_other_alone_in_the_dark_games_are_not_taken():
    hits = [hit(1, "Alone in the Dark", 1992), hit(2, "Alone in the Dark", 2008), hit(3, "Alone in the Dark", 2024), hit(4, "Alone in the Dark", 2024, kind=1)]

    assert logic.pick_items(hits, "Alone in the Dark", 2024) == [3]


def test_a_name_that_only_contains_ours_is_no_match():
    assert logic.pick_items([hit(5, "Portal 2: Sixense Perceptual Pack", 2011)], "Portal 2", 2011) == []
    assert logic.pick_items([hit(5, "Portal", 2007)], "Portal 2", 2011) == []


def test_duplicates_are_all_returned_nearest_year_first_and_capped():
    assert logic.pick_items([hit(1, "Doom", 2013), hit(2, "Doom", 2016), hit(3, "Doom", 2015)], "Doom", 2016) == [2, 3, 1]
    many = [hit(n, "Doom", 2016) for n in range(1, 9)]
    assert logic.pick_items(many, "Doom", 2016) == [1, 2, 3, 4]  # MAX_ITEMS: each one is a request


def test_without_a_year_on_either_side_the_hits_are_used_after_those_that_match_by_year():
    assert logic.pick_items([hit(1, "Doom", None)], "Doom", 2016) == [1]
    assert logic.pick_items([hit(1, "Doom", 2016)], "Doom", None) == [1]
    assert logic.pick_items([hit(1, "Doom", None), hit(2, "Doom", 2016)], "Doom", 2016) == [2, 1]


def test_the_same_item_listed_twice_is_still_one_candidate():
    assert logic.pick_items([hit(3, "Doom", 2016), hit(3, "Doom", 2016)], "Doom", 2016) == [3]


def test_ids_and_types_given_as_text_are_understood_and_junk_hits_are_skipped():
    hits = ["nonsense", None, {"id": "x", "name": "Doom", "itemTypeId": 17}, {**hit(4, "Doom"), "releaseYear": "2016", "id": "4", "itemTypeId": "17"}, {**hit(6, "Doom"), "name": 7}]

    assert logic.pick_items(hits, "Doom", 2016) == [4]
    assert logic.pick_items([], "Doom", 2016) == []
    assert logic.pick_items([hit(1, "Doom")], "", 2016) == []


def test_the_votes_of_duplicate_items_are_added_up():
    a = {topic: logic.TopicVotes(0, 0) for topic in logic.ALL_TOPIC_IDS} | {165: logic.TopicVotes(21, 0), 214: logic.TopicVotes(17, 0)}
    b = {topic: logic.TopicVotes(0, 0) for topic in logic.ALL_TOPIC_IDS} | {165: logic.TopicVotes(37, 1), 214: logic.TopicVotes(31, 0)}

    merged = logic.merge_votes([a, b])

    assert merged[165] == logic.TopicVotes(58, 1) and merged[214] == logic.TopicVotes(48, 0) and merged[213] == logic.TopicVotes(0, 0)
    assert set(logic.merge_votes([])) == set(logic.ALL_TOPIC_IDS)


@pytest.mark.parametrize("yes, no, state", [
    (0, 0, NO_DATA),  # no vote at all is the only "no data"
    (1, 0, REPORTED), (2, 0, REPORTED), (3, 1, REPORTED),  # one report is a report (the counts are on the card); 75% exactly is reported
    (1, 1, DISPUTED), (2, 1, DISPUTED), (5, 4, DISPUTED), (2, 2, DISPUTED),  # Alone in the Dark (2024): spiders 1 yes and 1 no
    (0, 1, ABSENT), (1, 3, ABSENT), (0, 3, ABSENT),  # snakes 0 yes and 1 no; 25% exactly is absent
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


def test_the_other_creatures_are_judged_one_by_one():
    rows = {165: (10, 0), 214: (0, 9), 213: (9, 1), 332: (0, 5)}

    summary = logic.summarise(rows)

    assert summary["spiders"] == {"state": REPORTED, "yes": 10, "no": 0}
    assert summary["snakes"] == {"state": ABSENT, "yes": 0, "no": 9}
    creatures = summary["other"]["creatures"]
    assert list(creatures) == ["bugs", "dogs", "cats", "horses", "rats", "sharks", "crocodiles", "ghosts", "clowns", "dolls"]
    assert creatures["bugs"] == {"state": REPORTED} and creatures["crocodiles"] == {"state": ABSENT}  # not added together
    assert creatures["sharks"]["state"] == NO_DATA and summary["other"]["state"] == REPORTED
    assert logic.summarise({})["spiders"]["state"] == NO_DATA
    unlisted = logic.summarise({165: (0, 0)}, listed=False)
    assert {entry["state"] for entry in unlisted.values()} == {"unlisted"}  # no item found: not "no votes"
    assert {entry["state"] for entry in unlisted["other"]["creatures"].values()} == {"unlisted"}
    assert list(summary) == ["spiders", "snakes", "other"]


@pytest.mark.parametrize(
    ("creature", "rows", "expected"),
    [
        ("dogs", {153: (9, 1)}, "reported"),  # a dog dies, so there is a dog
        ("dogs", {153: (1, 1)}, "disputed"),
        ("dogs", {153: (0, 9)}, "nodata"),  # no dog dies: says nothing about a dog being there
        ("bugs", {213: (0, 9), 400: (3, 0)}, "reported"),
        ("bugs", {213: (0, 9), 400: (0, 9)}, "absent"),
        ("bugs", {432: (0, 9)}, "nodata"),  # no cockroaches is not no bugs
        ("bugs", {213: (1, 1), 400: (0, 9)}, "disputed"),
        ("rats", {409: (0, 2)}, "absent"),
        ("ghosts", {207: (9, 1)}, "reported"),  # "there's ghosts"
        ("ghosts", {207: (0, 9)}, "absent"),
        ("ghosts", {224: (9, 1)}, "reported"),  # someone is possessed: the fear is on screen
        ("ghosts", {224: (0, 9)}, "nodata"),  # nobody is possessed: says nothing about ghosts
        ("clowns", {174: (3, 3)}, "disputed"),
        ("clowns", {174: (0, 9)}, "absent"),
        ("dolls", {394: (9, 1)}, "reported"),  # "there are dolls or puppets"
        ("dolls", {295: (9, 1)}, "reported"),  # "there are mannequins" counts as dolls
        ("dolls", {295: (0, 9)}, "nodata"),  # no mannequins is not no dolls
        ("dolls", {394: (0, 9), 295: (3, 0)}, "reported"),
    ],
)
def test_harm_to_a_creature_counts_only_as_evidence_that_it_is_there(creature, rows, expected):
    """Also the "implies" side of the newer ones: a possession or a mannequin is evidence for ghosts or dolls, its absence is not evidence against them."""
    assert logic.creature_state(rows, logic.OTHER_CREATURES[creature]) == expected


@pytest.mark.parametrize(
    ("states", "expected"),
    [
        (["absent", "disputed", "reported"], "reported"),
        (["absent", "disputed", "nodata"], "disputed"),
        (["absent", "absent"], "absent"),
        (["absent", "nodata"], "nodata"),  # one nobody voted on must not read as "none of them"
        (["unlisted", "unlisted"], "unlisted"),
        ([], "nodata"),
    ],
)
def test_the_other_badge_takes_the_most_worrying_state(states, expected):
    assert logic.overall_state(states) == expected
