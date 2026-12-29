"""The rules of the content warnings, with no network and no database, so every one of them is testable on its own.

Three things are decided here and nowhere else:

1. Which topics the card shows (`TOPICS`, `OTHER_CREATURES`) and which of their topic ids make up each.
2. Which search hits are "the same game" (`pick_items`).
   DoesTheDogDie keeps no Steam id for an item (recorded by scripts/probe_ddd.py), so the only evidence is the name,
   the item type (17 is "Video Game") and the release year.
   A hit of another type, another name or another decade (the 1992 and the 2024 "Alone in the Dark") is never taken.
   Their users also create DUPLICATE items for one game (Baldur's Gate 3 has "Baldur's Gate 3" and "Baldur's Gate III", with different votes on each),
   so all the matching items are read and their votes added up (`merge_votes`), not just one.
   No match at all is "no data" on the card.
3. What a pair of vote counts is called (`badge_state`).
   Their data is user votes: a high share of "yes" is "reported by users", never "confirmed", and a low share is "reported absent", never "safe".
   Their terms forbid presenting it as verified or as a guarantee.
"""

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeGuard

#: Their item type id for video games (recorded by scripts/probe_ddd.py; a film or a book of the same name has another id).
VIDEO_GAME_TYPE_ID = 17

#: The card's own badges: our key -> the topic ids behind it (several ids of one key would have their votes added up).
TOPICS: dict[str, tuple[int, ...]] = {
    "spiders": (165,),
    "snakes": (214,),
}
@dataclass(frozen=True)
class Creature:
    """The topics that say something about one creature being in a game.

    `presence` topics ask whether it is there ("there are rats or mice"), so both their "yes" and their "no" votes count.
    `implies` topics ask what happens to it ("a dog dies"): a "yes" means the creature is there, which is all a phobia cares about,
    but a "no" only says it does not die, so it must never read as "absent".
    """

    presence: tuple[int, ...] = ()
    implies: tuple[int, ...] = ()


#: The creatures behind the third badge, "other", listed one by one in its pop-up and never added up with each other.
#: Ids recorded by `scripts/probe_ddd.py --creature-topics`, 2026-12-05; ghosts, clowns and dolls added on 2026-12-23.
#: Not all are creatures (a clown is a person, a doll a thing), which is why the badge and its pop-up are called "other" and "Other phobias".
#: Topics that do not name the creature ("a pet dies", "an animal attacks someone") cannot be used: they do not say which one.
OTHER_CREATURES: dict[str, Creature] = {
    "bugs": Creature(presence=(213,), implies=(400, 432)),  # "a bug is killed", "there are cockroaches" (a cockroach is a bug; no cockroaches is not no bugs)
    "dogs": Creature(implies=(153,)),
    "cats": Creature(implies=(186,)),
    "horses": Creature(implies=(183,)),
    "rats": Creature(presence=(409,)),
    "sharks": Creature(presence=(337,)),
    "crocodiles": Creature(presence=(332,)),
    # "someone is possessed" is the possession side of a haunting: a "yes" means the fear is on screen, a "no" says nothing about ghosts.
    "ghosts": Creature(presence=(207,), implies=(224,)),
    "clowns": Creature(presence=(174,)),
    # Mannequins and dolls are one fear here (they are figures of people):
    # "there are mannequins" can only add to the dolls, never take away ("no mannequins" is not "no dolls").
    "dolls": Creature(presence=(394,), implies=(295,)),
}
#: Every topic id we store, flat.
#: A stored copy that lacks one of them was made before that topic was added and is asked for again (`service.stored_copy`).
ALL_TOPIC_IDS: tuple[int, ...] = (
    *(topic_id for ids in TOPICS.values() for topic_id in ids),
    *(topic_id for creature in OTHER_CREATURES.values() for topic_id in (*creature.presence, *creature.implies)),
)

#: A stored answer is shown, and trusted, for this long; their terms ask for a refresh at least every 30 days, and the purge command deletes older rows.
FLAGS_MAX_AGE_DAYS = 30

#: Years may differ by this much between Steam and them: they date a game from its early access, Steam from the release we hold
#: (Grounded is 2020 there and 2022 on Steam; Subnautica 2014 and 2018, found by `scripts/probe_ddd.py` on 2026-12-08).
#: Ten, because a game released in seasons or episodes can take that long to be "done" (The Long Dark: first season 2017, last one 2026), and a miss shows as "unlisted".
#: Not wider: the year is all that tells a game from a later one of the same name, and those are 11 years or more apart in the cases known
#: (Resident Evil 4: 2005 and 2023; Prey: 2006 and 2017).
#: Within ten with the same exact name and type, the nearest year comes first.
YEAR_TOLERANCE = 10
#: The same for a match that needed the "remake" or "remastered" word ignored: a remake has the year of the game it is, so there is no room for another one.
REMAKE_YEAR_TOLERANCE = 1

#: At least this many votes before a topic is called anything but "no data".
#: One report is a report (the card shows the counts, so "1 yes, 0 no" is plain to see);
#: an earlier threshold of three hid the answers of small, real pages such as "Alone in the Dark" (2024: 1 yes and 1 no for spiders).
MIN_VOTES = 1
#: How many duplicate items are read for one game (each is one request).
MAX_ITEMS = 4
#: Share of "yes" votes from which a topic is "reported by users", and at or under which it is "reported absent"; in between it is "disputed".
REPORTED_SHARE = 0.75
ABSENT_SHARE = 0.25

#: The words of a badge's state, which the page maps to a mark and a caption (never colour alone).
#: `nodata` = the game is on DoesTheDogDie.com but nobody has voted on this topic;
#: `unlisted` = we found no item for the game there at all (a different thing to tell the person: "nothing reported" and "not looked up there" must not read the same).
REPORTED, ABSENT, DISPUTED, NO_DATA, UNLISTED = "reported", "absent", "disputed", "nodata", "unlisted"


ROMAN = {"ii": "2", "iii": "3", "iv": "4", "vi": "6", "vii": "7", "viii": "8", "ix": "9"}


def normalise(name: str) -> str:
    """A name reduced to what identifies it: no case, no accents, no trademark signs, "&" as "and", no punctuation, single spaces.
    So `Assassin's Creed® Chronicles: China` and `Assassins Creed Chronicles China` compare equal."""
    # Marks and apostrophes go first and without leaving a gap (so "Assassin's" is "assassins", not "assassin s"), before NFKD can turn "™" into the letters "TM".
    text = unicodedata.normalize("NFKD", re.sub("[™®©'’`]", "", name)).casefold().replace("&", " and ")
    text = "".join(char for char in text if not unicodedata.combining(char))
    words = re.sub(r"\s+", " ", re.sub(r"[^0-9a-z]+", " ", text)).strip().split(" ")
    # "Baldur's Gate III" and "Baldur's Gate 3" are one game.
    # Only the unambiguous numerals: a lone "I", "V" or "X" is as likely a letter as a number.
    return " ".join(ROMAN.get(word, word) for word in words)


def _is_count(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _year(hit: dict[str, Any]) -> int | None:
    value = hit.get("releaseYear")
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return int(value) if isinstance(value, str) and value.strip().isdigit() else None


def _base_name(name: str) -> str:
    """A normalised name without a trailing "remake" or "remastered": Steam's "Resident Evil 4" (2023) is "Resident Evil 4 Remake" there.
    The old game of that name is kept apart by the year, not by the name."""
    return re.sub(r" (?:remake|remastered)$", "", name)


def _is_video_game(hit: dict[str, Any]) -> bool:
    return str(hit.get("itemTypeId")) == str(VIDEO_GAME_TYPE_ID)


def _nearest(hits: list[Any], year: int | None, same_name: Callable[[str], bool], tolerance: int, need_years: bool = False) -> list[int]:
    """Item ids of the video games among `hits` whose normalised name passes `same_name` and whose year is within `tolerance`, nearest first.
    A hit without a year (or ours missing) is usable but last, unless `need_years` is set: then it is not usable at all."""
    candidates: dict[int, int] = {}  # item id -> distance in years
    for hit in hits:
        if not isinstance(hit, dict) or not _is_video_game(hit) or not isinstance(hit.get("name"), str):
            continue
        raw_id = hit.get("id")
        item_id = raw_id if isinstance(raw_id, int) and not isinstance(raw_id, bool) else int(raw_id) if isinstance(raw_id, str) and raw_id.isdigit() else None
        if item_id is None or not same_name(normalise(hit["name"])):
            continue
        theirs = _year(hit)
        if year is not None and theirs is not None:
            distance = abs(theirs - year)
            if distance > tolerance:
                continue
        elif need_years:
            continue
        else:
            distance = tolerance + 1  # no year to compare: usable, but after any hit that does match by year
        candidates[item_id] = min(distance, candidates.get(item_id, distance))
    return [item_id for item_id, _ in sorted(candidates.items(), key=lambda pair: (pair[1], pair[0]))][:MAX_ITEMS]


def pick_items(hits: list[Any], name: str, year: int | None) -> list[int]:
    """The ids of the items that are this game, nearest release year first, at most `MAX_ITEMS`; an empty list when none is safe to take.

    A hit counts when it is a video game, its normalised name equals ours, and, if both years are known, they are within `YEAR_TOLERANCE`.
    A hit without a year is usable but comes after every hit that matches by year.
    The same id listed twice counts once.

    Only when nothing matches that way, a trailing "remake" or "remastered" is ignored in both names,
    and then the years must be known and within `REMAKE_YEAR_TOLERANCE`:
    Steam's "Resident Evil 4" (2023) is "Resident Evil 4 Remake" there, but "Call of Duty: Modern Warfare Remastered" (2016)
    is the old game's remaster and must never stand in for the 2019 "Call of Duty: Modern Warfare" when that one has no page of its own.
    """
    wanted = normalise(name)
    if not wanted:
        return []
    exact = _nearest(hits, year, lambda theirs: theirs == wanted, YEAR_TOLERANCE)
    if exact:
        return exact
    return _nearest(hits, year, lambda theirs: _base_name(theirs) == _base_name(wanted), REMAKE_YEAR_TOLERANCE, need_years=True)


#: The words a store puts after a game's name for a re-release that DoesTheDogDie keeps under the plain name.
#: Order matters: the long phrase first, or "Year Edition" would be taken for "<word> Edition" and "Game of the" would be left behind.
_EDITION_WORDS = re.compile(
    r"""
    [\s:,\-\u2013\u2014]*                                   # the separator in front ("Skyrim - Special Edition", "Fallout 4: GOTY")
    \(?\s*                                                 # an opening bracket, if the edition is in brackets
    (?:
        (?:the\s+)?game\s+of\s+the\s+year(?:\s+edition)?     # "Game of the Year Edition", "The Game of the Year"
      | \bgoty\b(?:\s+edition)?                            # "GOTY", "GOTY Edition"
      | (?:digital\s+)?[\w'\u2019.&+]+\s+edition\b         # "Special Edition", "Legendary Edition", "Digital Deluxe Edition"
    )
    \s*\)?                                                 # the closing bracket
    """,
    re.IGNORECASE | re.VERBOSE,
)


def without_edition(name: str) -> str | None:
    """The name with its "... Edition" or "GOTY" part removed, or None when there is nothing to remove (or nothing would be left).

    Steam sells re-releases under names such as "The Elder Scrolls V: Skyrim Special Edition", which DoesTheDogDie lists as "The Elder Scrolls V: Skyrim":
    users vote on the game, not on each box it came in.
    The caller asks for this name only after the full name found nothing, and the match rules (type, name, year) are the same as for any other name,
    so a wrong guess shows up as "unlisted", never as another game's votes.
    Only the "Edition" word and the one word before it go, plus the "Game of the Year" phrases and "GOTY" (see `_EDITION_WORDS`);
    other suffixes ("Remastered", "Director's Cut") are left alone on purpose.
    """
    stripped = _EDITION_WORDS.sub(" ", name, count=1)
    stripped = re.sub(r"\(\s*\)|\[\s*\]", " ", stripped)  # brackets that held nothing but the edition
    stripped = re.sub(r"\s+([:,])", r"\1", re.sub(r"\s+", " ", stripped)).strip(" :,-\u2013\u2014")
    if not normalise(stripped) or normalise(stripped) == normalise(name):
        return None
    return stripped


def searchable_name(name: str) -> str:
    """The name as it is asked for and compared: no trademark signs and no year in brackets, tidy spaces.

    Steam sells "Call of Duty®: Modern Warfare®", their site lists "Call of Duty Modern Warfare", and their search does not find the first spelling.
    A year in round brackets, "Prey (2006)", is how a store tells two games of one name apart;
    it is not part of the name there, and the year we hold already does that job.
    The signs are removed without leaving a gap ("Assassin's Creed®" stays one word), the same as `normalise` does when it compares.
    """
    text = re.sub("[\u2122\u00ae\u00a9\u2120]", "", name)  # TM, (R), (C), SM
    text = re.sub(r"\(\s*(?:19|20)\d{2}\s*\)", " ", text)
    return re.sub(r"\s+([:,])", r"\1", re.sub(r"\s+", " ", text)).strip()


#: Series names that Steam puts in front of each game's own title and that their site leaves out: "The Dark Pictures Anthology: Man of Medan" is "Man of Medan" there.
#: A list and not "everything before the colon", because for most games the part before the colon IS the name
#: ("Call of Duty: Modern Warfare" must not become "Modern Warfare").
#: Add a series only after seeing, with `scripts/probe_ddd.py`, that their site lists it without the prefix.
SERIES_PREFIXES: tuple[str, ...] = ("The Dark Pictures Anthology",)
_SERIES_PREFIX = re.compile(r"^\s*(?:" + "|".join(re.escape(prefix) for prefix in SERIES_PREFIXES) + r")\s*[:\-\u2013\u2014]\s*", re.IGNORECASE)


def without_series_prefix(name: str) -> str | None:
    """The name without a listed series prefix (`SERIES_PREFIXES`) and its separator, or None when it has none or nothing would be left."""
    stripped = _SERIES_PREFIX.sub("", name, count=1).strip()
    return stripped if normalise(stripped) and stripped != name.strip() else None


def alternative_names(name: str) -> list[str]:
    """The other names to ask for, in order, when `name` (already `searchable_name`) found nothing: without its edition part, then also without its series prefix.
    At most two, because each costs up to two requests and a game that is simply not listed pays for all of them."""
    names: list[str] = []
    shorter = without_edition(name)
    if shorter:
        names.append(shorter)
    shortest = without_series_prefix(shorter or name)
    if shortest:
        names.append(shortest)
    return names


@dataclass(frozen=True)
class TopicVotes:
    yes: int
    no: int


def votes_by_topic(stats: Any) -> dict[int, TopicVotes]:
    """Our topic ids -> their votes, read from an item's `topicItemStats`.
    A topic missing from the list has no votes (0 and 0); entries of the wrong shape and negative or non-integer counts are ignored rather than trusted."""
    found: dict[int, TopicVotes] = {topic_id: TopicVotes(0, 0) for topic_id in ALL_TOPIC_IDS}
    if not isinstance(stats, list):
        return found
    for entry in stats:
        if not isinstance(entry, dict):
            continue
        topic_id, yes, no = entry.get("topicId"), entry.get("yesSum"), entry.get("noSum")
        if topic_id in found and _is_count(yes) and _is_count(no):
            found[topic_id] = TopicVotes(yes, no)
    return found


def merge_votes(items: list[dict[int, TopicVotes]]) -> dict[int, TopicVotes]:
    """Add up the votes of several items (duplicates of one game) topic by topic."""
    merged = {topic_id: TopicVotes(0, 0) for topic_id in ALL_TOPIC_IDS}
    for votes in items:
        for topic_id, vote in votes.items():
            if topic_id in merged:
                merged[topic_id] = TopicVotes(merged[topic_id].yes + vote.yes, merged[topic_id].no + vote.no)
    return merged


def badge_state(yes: int, no: int) -> str:
    """`reported` / `absent` / `disputed` / `nodata` for a pair of vote counts (thresholds above)."""
    total = yes + no
    if total < MIN_VOTES:
        return NO_DATA
    share = yes / total
    if share >= REPORTED_SHARE:
        return REPORTED
    if share <= ABSENT_SHARE:
        return ABSENT
    return DISPUTED


def _entry(rows: dict[int, tuple[int, int]], topic_ids: tuple[int, ...], listed: bool) -> dict[str, int | str]:
    yes = sum(rows.get(topic_id, (0, 0))[0] for topic_id in topic_ids)
    no = sum(rows.get(topic_id, (0, 0))[1] for topic_id in topic_ids)
    return {"state": badge_state(yes, no) if listed else UNLISTED, "yes": yes, "no": no}


def overall_state(states: list[str]) -> str:
    """The "other" badge's state from its creatures' states: the most worrying one wins.
    "absent" only when EVERY creature is reported absent: one nobody voted on must not hide behind the others.
    (With creatures that have only `implies` topics that cannot happen: nothing there says a dog is absent.)"""
    for state in (UNLISTED, REPORTED, DISPUTED):
        if state in states:
            return state
    return ABSENT if states and all(state == ABSENT for state in states) else NO_DATA


def creature_state(rows: dict[int, tuple[int, int]], creature: Creature) -> str:
    """One creature's state (see `Creature`).
    Each topic is judged on its own: votes on different questions are not added up.
    An `implies` topic counts only when it says something happens ("reported" or "disputed")."""
    present = str(_entry(rows, creature.presence, True)["state"]) if creature.presence else NO_DATA
    implied = [badge_state(*rows.get(topic_id, (0, 0))) for topic_id in creature.implies]
    for state in (REPORTED, DISPUTED):
        if state == present or state in implied:
            return state
    return present


def summarise(rows: dict[int, tuple[int, int]], listed: bool = True) -> dict[str, dict[str, Any]]:
    """The page's three badges from stored counts (topic id -> (yes, no)):
    `{"spiders": {"state", "yes", "no"}, "snakes": ..., "other": {"state", "creatures": {"bugs": {"state"}, ...}}}`.
    `listed` is False when no item of DoesTheDogDie.com matched the game: every state is then `unlisted`, whatever the (zero) counts say."""
    summary: dict[str, dict[str, Any]] = {key: _entry(rows, ids, listed) for key, ids in TOPICS.items()}
    creatures = {key: {"state": creature_state(rows, creature) if listed else UNLISTED} for key, creature in OTHER_CREATURES.items()}
    summary["other"] = {"state": overall_state([str(entry["state"]) for entry in creatures.values()]), "creatures": creatures}
    return summary
