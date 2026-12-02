"""The rules of the content warnings, with no network and no database, so every one of them is testable on its own.

Three things are decided here and nowhere else:

1. Which topics the card shows (`TOPICS`) and which of their topic ids make up each.
2. Whether a search hit is "the same game" (`pick_item`).
   DoesTheDogDie keeps no Steam id for an item (recorded by scripts/probe_ddd.py), so the only evidence is the name,
   the item type (17 is "Video Game") and the release year.
   A wrong match would put another game's warnings on the card, which is worse than showing nothing,
   so every doubt ends in "no match", which the card words as "no data".
3. What a pair of vote counts is called (`badge_state`).
   Their data is user votes: a high share of "yes" is "reported by users", never "confirmed", and a low share is "reported absent", never "safe".
   Their terms forbid presenting it as verified or as a guarantee.
"""

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, TypeGuard

#: Their item type id for video games (recorded by scripts/probe_ddd.py; a film or a book of the same name has another id).
VIDEO_GAME_TYPE_ID = 17

#: What the card shows: our key -> the topic ids behind it.
#: Ids as recorded by the second probe (2026-11-26/28); "other" adds up bugs and crocodiles,
#: the two neighbours of spiders and snakes that people ask for, so the card has three badges and the table four rows per game.
TOPICS: dict[str, tuple[int, ...]] = {
    "spiders": (165,),
    "snakes": (214,),
    "other": (213, 332),
}
#: Every topic id we store, flat.
ALL_TOPIC_IDS: tuple[int, ...] = tuple(topic_id for ids in TOPICS.values() for topic_id in ids)

#: A stored answer is shown, and trusted, for this long; their terms ask for a refresh at least every 30 days, and the purge command deletes older rows.
FLAGS_MAX_AGE_DAYS = 30

#: Years may differ by this much between Steam and them (early access: Grounded is 2020 there and 2022 on Steam).
YEAR_TOLERANCE = 3

#: Fewer votes than this say too little to call anything "reported" or "absent".
MIN_VOTES = 3
#: Share of "yes" votes from which a topic is "reported by users", and at or under which it is "reported absent"; in between it is "disputed".
REPORTED_SHARE = 0.75
ABSENT_SHARE = 0.25

#: The words of a badge's state, which the page maps to a mark and a caption (never colour alone).
REPORTED, ABSENT, DISPUTED, NO_DATA = "reported", "absent", "disputed", "nodata"


def normalise(name: str) -> str:
    """A name reduced to what identifies it: no case, no accents, no trademark signs, "&" as "and", no punctuation, single spaces.
    So `Assassin's Creed® Chronicles: China` and `Assassins Creed Chronicles China` compare equal."""
    # Marks and apostrophes go first and without leaving a gap (so "Assassin's" is "assassins", not "assassin s"), before NFKD can turn "™" into the letters "TM".
    text = unicodedata.normalize("NFKD", re.sub("[™®©'’`]", "", name)).casefold().replace("&", " and ")
    text = "".join(char for char in text if not unicodedata.combining(char))
    return re.sub(r"\s+", " ", re.sub(r"[^0-9a-z]+", " ", text)).strip()


def _is_count(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _year(hit: dict[str, Any]) -> int | None:
    value = hit.get("releaseYear")
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return int(value) if isinstance(value, str) and value.strip().isdigit() else None


def _is_video_game(hit: dict[str, Any]) -> bool:
    return hit.get("itemTypeId") == VIDEO_GAME_TYPE_ID


def pick_item(hits: list[Any], name: str, year: int | None) -> int | None:
    """The id of the item that is this game, or None when there is no safe match.

    A hit counts when it is a video game, its normalised name equals ours, and, if both years are known, they are within `YEAR_TOLERANCE`.
    Several candidates are not guessed between, except when one is clearly nearer in year than all the others; two equally near are "no match".
    """
    wanted = normalise(name)
    if not wanted:
        return None
    candidates: list[tuple[int, int]] = []  # (distance in years, item id)
    for hit in hits:
        if not isinstance(hit, dict) or not _is_video_game(hit) or not isinstance(hit.get("id"), int) or not isinstance(hit.get("name"), str):
            continue
        if normalise(hit["name"]) != wanted:
            continue
        theirs = _year(hit)
        if year is not None and theirs is not None:
            distance = abs(theirs - year)
            if distance > YEAR_TOLERANCE:
                continue
        else:
            distance = YEAR_TOLERANCE + 1  # no year to compare: usable, but loses to any hit that does match by year
        if (distance, hit["id"]) not in candidates:
            candidates.append((distance, hit["id"]))
    if not candidates:
        return None
    candidates.sort()
    if len({item_id for _, item_id in candidates}) == 1:
        return candidates[0][1]
    if candidates[0][0] < candidates[1][0]:
        return candidates[0][1]
    return None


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


def summarise(rows: dict[int, tuple[int, int]]) -> dict[str, dict[str, int | str]]:
    """The page's three badges from stored counts (topic id -> (yes, no)): `{"spiders": {"state", "yes", "no"}, ...}`.
    A key that adds up several topics sums their votes first, so one bug report and one crocodile report are two votes for "other", not two badges."""
    summary: dict[str, dict[str, int | str]] = {}
    for key, topic_ids in TOPICS.items():
        yes = sum(rows.get(topic_id, (0, 0))[0] for topic_id in topic_ids)
        no = sum(rows.get(topic_id, (0, 0))[1] for topic_id in topic_ids)
        summary[key] = {"state": badge_state(yes, no), "yes": yes, "no": no}
    return summary
