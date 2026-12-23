"""Second look at the card's sources: how a Steam game is found on DoesTheDogDie, and where Steam's tag NAMES come from.

    poetry run python -X utf8 -m scripts.probe_ddd --ddd-key YOUR_DOESTHEDOGDIE_KEY > output2.txt 2>&1

Why this exists (after scripts/probe_game_details.py):
the DoesTheDogDie API v3 documentation (the PDF the owner attached) answers most of the first probe's questions on paper:
`GET /items?name=..&releaseYear=..` finds an item, `GET /items/{id}` carries `topicItemStats` (`yesSum`, `noSum`, `numComments`, `severity`),
`GET /topics` lists every topic.
It does NOT say three things this script settles with real answers:

1. Which `itemTypeName` do video games have (the docs show only Movie, TV and Book), and does the search by name + year return the game or a film of the same name?
2. Is there any field that links an item to a Steam app (the docs list tmdbId and imdbId only)?
   If there is not, a game is matched by name and release year, and the card must say so.
3. What are the real ids and names of the topics about spiders and snakes (so the table can store the topic id, not a guess of its name)?

And one question about Steam: the first probe returned tags and categories as bare ids.
A name for each id is needed. This script tries `IStoreService/GetTagList/v1`
(and says plainly what it answers; if it refuses, the next step is another source).

Requests made, in order (plain GETs, nothing written anywhere, `--pause` seconds apart;
the free tier allows 30 a minute and 5,000 a month, this makes about 3 + 3 per game):
`/itemtypes`, `/topics`, then for each `--games` entry (`Name:Year`) a search by name and year, a plain search, and the details of the best hit; and the Steam tag list.
Your key is never printed: it is replaced by `<key>` everywhere, like in the first probe.
Answers are summarised, never dumped.

The games to try can be listed with `--games "Name:Year" ...`; `NAMING_GAMES` below is a ready list of confusingly named ones.
Part 3 prints "THE APP WOULD TAKE" for each game: the items `logic.pick_items` accepts out of the hits, which is what the card would show.
(The probe's "chosen for the details" line is its own simpler pick and only decides which item part 3 reads in full.)

`--creature-topics` is a separate, later question, and replaces the four parts above:

    poetry run python -X utf8 -m scripts.probe_ddd --creature-topics --ddd-key YOUR_DOESTHEDOGDIE_KEY > creatures.txt 2>&1

The card's "Other" pop-up needs the real topic ids behind each creature.
This mode asks `/topics` once, lists every topic that mentions a creature word,
then reads games full of animals (the way the app finds them: `logic.pick_items`, duplicates added up)
and prints the votes per topic, so a dead topic can be told from a used one.
It also shows whether `GET /items/{id}` already carries those topics' stats, which decides whether the pop-up costs extra requests.
A word match is only a lead: "a dog dies" mentions a dog and is not about a dog being on screen, so a person picks the ids from the list.
At most 1 + 6 requests per game.
"""

import argparse
import json
import re
import sys
from typing import Any, TextIO

import httpx

from app.doesthedogdie import logic
from scripts.probe_game_details import API_BASE, DDD_BASE, Probe
from scripts.probe_wishlist import TIMEOUT

#: Spiders and snakes are what the card shows first; the other words find neighbours (the topic list may call them "arachnids" or "reptiles").
TOPIC_WORDS = ("spider", "snake", "arachn", "reptile", "insect", "bug")

#: Grounded (spiders), Portal 2, Hollow Knight: games the first probe already used, so the answers can be compared.
DEFAULT_GAMES = ("Grounded:2022", "Portal 2:2011", "Hollow Knight:2017")
#: Names that are easy to mix up, for `--games`, as Steam spells them (the app's year comes from Steam):
#: the whole Call of Duty: Modern Warfare family, and a game developed over many years.
#: Years are from memory and not checked on Steam; "Modern Warfare 4" (2026) is the owner's word.
NAMING_GAMES = (
    "Call of Duty 4: Modern Warfare:2007", "Call of Duty: Modern Warfare 2:2009", "Call of Duty: Modern Warfare 3:2011",
    "Call of Duty: Advanced Warfare:2014", "Call of Duty: Infinite Warfare:2016", "Call of Duty: Modern Warfare Remastered:2016",
    "Call of Duty: Modern Warfare:2019", "Call of Duty: Modern Warfare II:2022", "Call of Duty: Modern Warfare III:2023",
    "Call of Duty: Modern Warfare 4:2026", "The Long Dark:2017",
)

#: Games with plenty of animals in them, for `--creature-topics`: a topic nobody voted on even here is not worth a row.
CREATURE_GAMES = ("Grounded:2022", "The Witcher 3: Wild Hunt:2015", "Red Dead Redemption 2:2019", "The Elder Scrolls V: Skyrim:2011", "Subnautica:2018", "Resident Evil 4:2023", "Elden Ring:2022", "Five Nights at Freddy's:2014", "Phasmophobia:2020", "Silent Hill 2:2024")

#: Creature -> the words that point at one of its topics, matched as whole words with an optional plural ("rat" must not find "pirate", "bat" must not find "combat").
#: Spiders and snakes already have badges of their own; they are listed as a control, since their ids (165, 214) are known.
CREATURES: dict[str, tuple[str, ...]] = {
    "spiders (control)": ("spider", "arachnid", "arachnophobia", "tarantula"),
    "snakes (control)": ("snake", "serpent"),
    "insects / bugs": ("insect", "bug", "cockroach", "ant", "maggot", "mosquito", "mosquitoes"),
    "dogs / wolves": ("dog", "wolf", "wolves"),
    "rats / mice": ("rat", "mouse", "mice", "rodent"),
    "sharks / sea monsters": ("shark", "sea monster", "sea creature", "kraken"),
    "bees / wasps": ("bee", "wasp", "hornet"),
    "bats": ("bat",),
    "birds / crows": ("bird", "crow", "raven"),
    "crabs / lobsters": ("crab", "lobster", "crustacean"),
    "frogs / toads": ("frog", "toad", "amphibian"),
    "crocodiles": ("crocodile", "alligator"),
}
#: Creatures that join only if DoesTheDogDie turns out to have enough topics and votes for them.
CANDIDATE_CREATURES: dict[str, tuple[str, ...]] = {
    "cats": ("cat", "kitten"),
    "horses": ("horse",),
    "bears": ("bear",),
    "big cats": ("big cat", "lion", "tiger", "leopard", "panther"),
    "dinosaurs": ("dinosaur",),
    "chickens": ("chicken", "rooster"),
    "butterflies": ("butterfly", "butterflies", "moth"),
    # Not animals but what people fear in a game (the owner's list, 2026-12-22: "ghosts (possession), clowns, mannequins, dolls";
    # rabbits and dragons were seen on Skyrim's page too).
    # The word list is only a lead: `ghost` also finds "ghosts of the dead", the person picks the ids that really say the thing is on screen.
    "ghosts": ("ghost", "possession", "possessed", "haunted", "poltergeist"),
    "clowns": ("clown", "jester"),
    "dolls": ("doll", "mannequin", "puppet", "ventriloquist"),
    "rabbits": ("rabbit", "bunny", "bunnies", "hare"),
    "dragons": ("dragon",),
}

#: What the documentation says an item has; anything else in an answer is reported as an extra field (a Steam link would show up there).
DOCUMENTED_ITEM_KEYS = {"id", "name", "genres", "releaseYear", "itemTypeId", "itemTypeName", "tmdbId", "imdbId", "backgroundImage", "posterImage", "overview", "topicItemStats"}

#: Item types that are not games, to pick a game among the hits.
NOT_GAMES = {"movie", "tv", "book"}

#: How many search hits are listed per search.
HITS_SHOWN = 8


def parse_game(text: str) -> tuple[str, int | None]:
    """`"Portal 2:2011"` -> (`"Portal 2"`, 2011); a missing or bad year gives None (the name may itself contain a colon, so the LAST colon is the separator)."""
    name, _, year = text.rpartition(":")
    if name and year.strip().isdigit():
        return name.strip(), int(year)
    return text.strip(), None


def hit_line(hit: Any) -> str:
    """One compact line per search hit: the fields that decide whether it is the game, and any field the documentation does not list."""
    if not isinstance(hit, dict):
        return f"  (not an object: {str(hit)[:60]})"
    extra = sorted(set(hit) - DOCUMENTED_ITEM_KEYS)
    return f"  id {hit.get('id')} | {hit.get('name')!r} | type {hit.get('itemTypeName')!r} (id {hit.get('itemTypeId')}) | year {hit.get('releaseYear')} | tmdb {hit.get('tmdbId')} imdb {hit.get('imdbId')}" + (f" | EXTRA FIELDS: {', '.join(extra)}" if extra else "")


def as_list(body: Any) -> list[Any]:
    """The hits of a search answer: the docs show a bare list, but an object that wraps one (`items`, `results`) is accepted too, as the first probe's reader did."""
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        for value in body.values():
            if isinstance(value, list):
                return value
    return []


def best_hit(hits: list[Any], year: int | None) -> Any:
    """The hit to look at in detail: a non-film, non-TV, non-book item of the right year, then any non-film item, then the first hit."""
    objects = [hit for hit in hits if isinstance(hit, dict)]
    games = [hit for hit in objects if str(hit.get("itemTypeName", "")).lower() not in NOT_GAMES]
    for pool in (games, objects):
        for hit in pool:
            if year is None or hit.get("releaseYear") == year:
                return hit
        if pool:
            return pool[0]
    return None


def topic_matches(topics: list[Any]) -> list[Any]:
    """Topics whose name, keywords or wording mention a creature word."""
    found = []
    for topic in topics:
        if isinstance(topic, dict) and any(word in json.dumps(topic, default=str).lower() for word in TOPIC_WORDS):
            found.append(topic)
    return found


def creature_words(topic: dict[str, Any]) -> dict[str, str]:
    """The creatures a topic mentions -> the field that mentions it (the topic's `name` wins over any other field).
    Every text field is searched, because which fields a topic has is not documented well enough to name them."""
    texts = {key: value if isinstance(value, str) else json.dumps(value, default=str) for key, value in topic.items() if isinstance(value, (str, list, dict))}
    fields = sorted(texts, key=lambda key: key != "name")
    found: dict[str, str] = {}
    for creature, words in {**CREATURES, **CANDIDATE_CREATURES}.items():
        pattern = re.compile(r"\b(?:" + "|".join(map(re.escape, words)) + r")(?:s|es)?\b", re.IGNORECASE)
        field = next((key for key in fields if pattern.search(texts[key])), None)
        if field is not None:
            found[creature] = field
    return found


def item_votes(stats: list[Any]) -> dict[int, tuple[int, int]]:
    """Topic id -> (yes, no) for every well-formed entry of an item's `topicItemStats` (`logic.votes_by_topic` keeps only the topics the card already shows)."""
    votes: dict[int, tuple[int, int]] = {}
    for entry in stats:
        if isinstance(entry, dict) and all(isinstance(entry.get(key), int) for key in ("topicId", "yesSum", "noSum")):
            votes[entry["topicId"]] = (entry["yesSum"], entry["noSum"])
    return votes


def run_creatures(ddd_key: str, games: list[tuple[str, int | None]], pause: float, base: str, out: TextIO) -> None:
    """The `--creature-topics` mode (see the module docstring)."""
    headers = {"X-API-KEY": ddd_key, "Accept": "application/json"}
    with httpx.Client(timeout=TIMEOUT, follow_redirects=False) as client:
        probe = Probe(client, [ddd_key], 3, pause, out)
        topics = as_list(probe.get("topics", f"{base}/topics", None, headers, shape=False))
        matches: dict[int, tuple[str, dict[str, str]]] = {}  # topic id -> (name, creature -> field)
        for topic in topics:
            if isinstance(topic, dict) and isinstance(topic.get("id"), int):
                words = creature_words(topic)
                if words:
                    matches[topic["id"]] = (str(topic.get("name")), words)
        probe.say(f"{len(topics)} topic(s) in total, {len(matches)} mention a creature word")
        if not matches:
            probe.say("Nothing to count. Paste everything above this line back into the chat.")
            return

        totals = {topic_id: [0, 0, 0] for topic_id in matches}  # yes, no, games with at least one "yes"
        for name, year in games:
            probe.say(f"\n##### {name!r}, year {year}")
            exact = {"name": name, **({"releaseYear": str(year)} if year else {})}
            hits = as_list(probe.get("search by name and year", f"{base}/items", exact, headers, shape=False))
            item_ids = logic.pick_items(hits, name, year)
            if len(item_ids) < 2:  # the same second search as app/doesthedogdie/client.py
                hits += as_list(probe.get("plain search", f"{base}/items", {"q": name}, headers, shape=False))
                item_ids = logic.pick_items(hits, name, year)
            if not item_ids:
                probe.say("no item the app would take for this game")
                continue
            summed: dict[int, tuple[int, int]] = {}
            for item_id in item_ids:
                detail = probe.get(f"item {item_id}", f"{base}/items/{item_id}", None, headers, shape=False)
                inner = detail.get("item") if isinstance(detail, dict) and isinstance(detail.get("item"), dict) else detail
                stats = inner.get("topicItemStats") if isinstance(inner, dict) else None
                if not isinstance(stats, list):
                    probe.say("no topicItemStats in that answer")
                    continue
                votes = item_votes(stats)
                known = ", ".join(f"{topic_id} {'yes' if topic_id in votes else 'NO'}" for topic_id in logic.ALL_TOPIC_IDS)
                probe.say(f"topicItemStats: {len(stats)} entr(ies); creature topics listed: {len(set(votes) & set(matches))} of {len(matches)}; the card's ids listed: {known}")
                for topic_id in set(votes) & set(matches):
                    yes, no = summed.get(topic_id, (0, 0))
                    summed[topic_id] = (yes + votes[topic_id][0], no + votes[topic_id][1])
            for topic_id, (yes, no) in summed.items():
                totals[topic_id][0] += yes
                totals[topic_id][1] += no
                totals[topic_id][2] += yes > 0

        for title, group in (("CREATURES", CREATURES), ("CANDIDATES (only if there is enough here)", CANDIDATE_CREATURES)):
            probe.say(f"\n##### {title}: topic id | votes over all games above (yes/no) | games with a yes | name")
            for creature in group:
                rows = sorted((topic_id for topic_id, (_, words) in matches.items() if creature in words), key=lambda topic_id: (-totals[topic_id][0], topic_id))
                probe.say(f"\n{creature}: {len(rows)} topic(s)")
                for topic_id in rows:
                    name, words = matches[topic_id]
                    yes, no, seen = totals[topic_id]
                    note = "" if words[creature] == "name" else f"   (word found in '{words[creature]}')"
                    probe.say(f"  {topic_id:>5} | {yes}/{no} | {seen} | {name}{note}")
        probe.say("\nDone. Paste everything above this line back into the chat.")


def run(ddd_key: str, games: list[tuple[str, int | None]], pause: float, bases: dict[str, str], out: TextIO) -> None:
    headers = {"X-API-KEY": ddd_key, "Accept": "application/json"}
    with httpx.Client(timeout=TIMEOUT, follow_redirects=False) as client:
        probe = Probe(client, [ddd_key], 3, pause, out)

        probe.say("##### 1. DoesTheDogDie item types (is there one for video games?)")
        types = probe.get("item types", f"{bases['ddd']}/itemtypes", None, headers, shape=False)
        for kind in as_list(types):
            probe.say(f"  id {kind.get('id')} | name {kind.get('name')!r} | slug {kind.get('slug')!r} | verb {kind.get('verb')!r}" if isinstance(kind, dict) else f"  {kind}")

        probe.say("\n##### 2. Topics (the ones about spiders, snakes and their neighbours, whole; and the keys a topic has)")
        topics = as_list(probe.get("topics", f"{bases['ddd']}/topics", None, headers, shape=False))
        probe.say(f"{len(topics)} topic(s) in total; keys of the first: {', '.join(topics[0]) if topics and isinstance(topics[0], dict) else '-'}")
        matches = topic_matches(topics)
        probe.say(json.dumps(matches[:12], indent=2, default=str)[:5000] if matches else "(no topic mentions " + ", ".join(TOPIC_WORDS) + ")")
        wanted_ids = {topic.get("id") for topic in matches if isinstance(topic, dict)}

        probe.say("\n##### 3. Finding games")
        for name, year in games:
            probe.say(f"\n--- {name!r}, year {year}")
            exact = {"name": name, **({"releaseYear": str(year)} if year else {})}
            by_name = as_list(probe.get(f"search by name and year: {name}", f"{bases['ddd']}/items", exact, headers, shape=False))
            by_query = as_list(probe.get(f"plain search: {name}", f"{bases['ddd']}/items", {"q": name}, headers, shape=False))
            for label, hits in (("name + releaseYear", by_name), ("q", by_query)):
                probe.say(f"hits of the search by {label}: {len(hits)}" + (f" (first {HITS_SHOWN} shown)" if len(hits) > HITS_SHOWN else ""))
                for hit in hits[:HITS_SHOWN]:
                    probe.say(hit_line(hit))
            taken = logic.pick_items(by_name, name, year)
            if len(taken) < 2:  # the same second look as app/doesthedogdie/client.py
                taken = logic.pick_items(by_name + by_query, name, year)
            names = {hit.get("id"): hit.get("name") for hit in by_name + by_query if isinstance(hit, dict)}
            probe.say("THE APP WOULD TAKE: " + (", ".join(f"{item_id} ({names.get(item_id)!r})" for item_id in taken) if taken else "nothing (the game shows as unlisted)"))
            chosen = best_hit(by_name or by_query, year)
            if not chosen:
                probe.say("no hit to look at in detail")
                continue
            probe.say(f"chosen for the details: id {chosen.get('id')} ({chosen.get('name')!r}, {chosen.get('itemTypeName')!r})")
            detail = probe.get(f"item {chosen.get('id')}", f"{bases['ddd']}/items/{chosen.get('id')}", None, headers, shape=False)
            if not isinstance(detail, dict):
                continue
            extra = sorted(set(detail) - DOCUMENTED_ITEM_KEYS)
            probe.say(f"keys of the item: {', '.join(detail)}" + (f"\nEXTRA FIELDS (not in the documentation): {', '.join(extra)}" if extra else ""))
            stats = detail.get("topicItemStats")
            stats = stats if isinstance(stats, list) else []
            probe.say(f"topicItemStats: {len(stats)} entr(ies); the creature ones (by topic id from part 2):")
            creature = [stat for stat in stats if isinstance(stat, dict) and (stat.get("topicId") in wanted_ids or any(word in str(stat.get("topicName", "")).lower() for word in TOPIC_WORDS))]
            probe.say(json.dumps(creature, indent=2, default=str)[:3000] if creature else "  (none: this item has no stats for those topics)")
            if stats and not creature:
                probe.say("a sample of what it does have: " + json.dumps(stats[:2], default=str)[:600])

    probe.say("\n##### 4. Steam tag names (IStoreService/GetTagList, without a key)")
    with httpx.Client(timeout=TIMEOUT, follow_redirects=False) as client:
        steam = Probe(client, [ddd_key], 3, pause, out)
        body = steam.get("tag list", f"{bases['api']}/IStoreService/GetTagList/v1/", {"language": "english"}, shape=False)
        inner = body.get("response") if isinstance(body, dict) else None
        tags = as_list(inner.get("tags")) if isinstance(inner, dict) else []
        steam.say(f"{len(tags)} tag(s); the first {min(5, len(tags))}: {json.dumps(tags[:5], default=str)}" if tags else "no tag list found in that answer (see the status line above)")
        steam.say("(for tag ids seen in the first probe, e.g. 1685 and 19, look them up in this list)")
    probe.say("\nDone. Paste everything above this line back into the chat.")


def main(argv: list[str] | None = None, out: TextIO | None = None) -> int:
    parser = argparse.ArgumentParser(description="Show how games are found on DoesTheDogDie and where Steam's tag names come from (see the module docstring).")
    parser.add_argument("--ddd-key", required=True, help="DoesTheDogDie API key (never printed)")
    parser.add_argument("--games", nargs="+", help='games as "Name:Year" (default: Grounded, Portal 2, Hollow Knight; with --creature-topics, a list of games full of animals)')
    parser.add_argument("--creature-topics", action="store_true", help="list the topics about creatures and their votes, instead of the four usual parts")
    parser.add_argument("--pause", type=float, default=2.5, help="seconds between requests (default 2.5, the free tier allows 30 a minute)")
    parser.add_argument("--ddd-base", default=DDD_BASE, help=argparse.SUPPRESS)
    parser.add_argument("--api-base", default=API_BASE, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    games = [parse_game(text) for text in args.games or (CREATURE_GAMES if args.creature_topics else DEFAULT_GAMES)]
    pause = max(0.0, args.pause)
    if args.creature_topics:
        run_creatures(args.ddd_key, games, pause, args.ddd_base, out or sys.stdout)
    else:
        run(args.ddd_key, games, pause, {"ddd": args.ddd_base, "api": args.api_base}, out or sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())