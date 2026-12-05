"""The rules of the content warnings, with no network and no database, so every one of them is testable on its own.

Three things are decided here and nowhere else:

1. Which topics the card shows (`TOPICS`) and which of their topic ids make up each.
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


def _is_video_game(hit: dict[str, Any]) -> bool:
    return str(hit.get("itemTypeId")) == str(VIDEO_GAME_TYPE_ID)


def pick_items(hits: list[Any], name: str, year: int | None) -> list[int]:
    """The ids of the items that are this game, nearest release year first, at most `MAX_ITEMS`; an empty list when none is safe to take.

    A hit counts when it is a video game, its normalised name equals ours, and, if both years are known, they are within `YEAR_TOLERANCE`.
    A hit without a year is usable but comes after every hit that matches by year.
    The same id listed twice counts once.
    """
    wanted = normalise(name)
    if not wanted:
        return []
    candidates: dict[int, int] = {}  # item id -> distance in years
    for hit in hits:
        if not isinstance(hit, dict) or not _is_video_game(hit) or not isinstance(hit.get("name"), str):
            continue
        raw_id = hit.get("id")
        item_id = raw_id if isinstance(raw_id, int) and not isinstance(raw_id, bool) else int(raw_id) if isinstance(raw_id, str) and raw_id.isdigit() else None
        if item_id is None or normalise(hit["name"]) != wanted:
            continue
        theirs = _year(hit)
        if year is not None and theirs is not None:
            distance = abs(theirs - year)
            if distance > YEAR_TOLERANCE:
                continue
        else:
            distance = YEAR_TOLERANCE + 1  # no year to compare: usable, but after any hit that does match by year
        candidates[item_id] = min(distance, candidates.get(item_id, distance))
    return [item_id for item_id, _ in sorted(candidates.items(), key=lambda pair: (pair[1], pair[0]))][:MAX_ITEMS]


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


def summarise(rows: dict[int, tuple[int, int]], listed: bool = True) -> dict[str, dict[str, int | str]]:
    """The page's three badges from stored counts (topic id -> (yes, no)): `{"spiders": {"state", "yes", "no"}, ...}`.
    A key that adds up several topics sums their votes first, so one bug report and one crocodile report are two votes for "other", not two badges.
    `listed` is False when no item of DoesTheDogDie.com matched the game: every badge is then `unlisted`, whatever the (zero) counts say."""
    summary: dict[str, dict[str, int | str]] = {}
    for key, topic_ids in TOPICS.items():
        yes = sum(rows.get(topic_id, (0, 0))[0] for topic_id in topic_ids)
        no = sum(rows.get(topic_id, (0, 0))[1] for topic_id in topic_ids)
        summary[key] = {"state": badge_state(yes, no) if listed else UNLISTED, "yes": yes, "no": no}
    return summary
