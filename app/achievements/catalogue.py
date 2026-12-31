"""The achievements: what they are called, what they say, which picture they wear and how many of something earns each step.

One `Family` is one achievement that can grow: "Kept promises" is a single badge that changes picture and colour as the number goes up,
so a person owns at most one badge per family and the table `user_achievements` holds one row per (person, family).
A family of a single step ("Legends Never Die") is a badge that never changes.

The names and texts are the owner's, in the owner's style (irony and black humour); change them here and nowhere else.
Only the figures in them ("5 promises kept") were rewritten to say what the counter really counts.
Pictures are `app/static/icons/icons8/<icon>.png`, drawn as masks and tinted by the step's colour level (`Tier.level`, tokens `--tier-1` ... `--tier-9` in themes.css),
so every file must be a one-colour picture on a transparent ground. `tests/unit/test_achievements.py` checks that each file exists and is used.
"""

from __future__ import annotations

from dataclasses import dataclass

#: How many colours there are (`--tier-1` ... `--tier-9` in themes.css).
LEVELS = 9
#: The colour of a badge that has one step only (gold, the fourth), so a lone badge does not look like a first step of something.
SINGLE_LEVEL = 4


@dataclass(frozen=True)
class Tier:
    """One step of a family: reached when the counter is at least `at`."""

    at: int
    icon: str  # file name without ".png"
    name: str
    text: str
    level: int  # colour, 1..LEVELS


@dataclass(frozen=True)
class Family:
    """A badge and its steps, lowest first.

    `counter` names what is counted (see `service.counters`), or is None for a badge that is handed out by an event (the first pick, the Konami code):
    those have exactly one step and `service.grant` gives them.
    `unit` is the word for the number in "next one at 25 games" (None: no progress is shown, as for a single step).
    """

    key: str
    counter: str | None
    unit: str | None
    tiers: tuple[Tier, ...]


def _levels(count: int) -> list[int]:
    """Colour levels for `count` steps, spread evenly over 1..LEVELS (one step gets `SINGLE_LEVEL`)."""
    if count == 1:
        return [SINGLE_LEVEL]
    return [1 + round(index * (LEVELS - 1) / (count - 1)) for index in range(count)]


def _family(key: str, counter: str | None, unit: str | None, steps: list[tuple[int, str, str, str]]) -> Family:
    levels = _levels(len(steps))
    return Family(key, counter, unit, tuple(Tier(at, icon, name, text, level) for (at, icon, name, text), level in zip(steps, levels, strict=True)))


def _years() -> Family:
    """One badge for the years with us: the picture is the number, the text changes only in the number (the owner's wish)."""
    steps = []
    for year in range(1, 21):
        unit = "year" if year == 1 else "years"
        steps.append((year, f"number-{year}", "The Light in the Heart", f"Loyalty is a rare blessing. When it finds you, hold it with reverence. {year} {unit} with us. Thank you!"))
    return _family("years", "years", "years", steps)


#: How many presses of "Fetch my games" during its cooldown earn "Yes, I'm special" (the 5th; the first four only get the usual "please wait").
COOLDOWN_HITS_FOR_BADGE = 5

#: Kept promises (and not one broken, and no betrayal) that make a person "The Chosen One".
#: The owner's rule says only "all challenges have been beaten", so this number is our reading of it.
#: It is the "HTTP 200 OK" step of the kept-promises family: the point is a clean record (not one broken promise) over a long road, and 25 was too easy to reach.
#: Once earned the badge stays, even if the library grows later.
#: A one-line change here; service.refresh reads it (the owner's thoughts: 200, 500, or the last step of 1000).
CHOSEN_ONE_KEPT_PROMISES = 200

FAMILIES: tuple[Family, ...] = (
    _family(
        "kept",
        "promises_kept",
        "promises",
        [
            (1, "promise", "Starting is the hardest", "The first promise is kept and a long road awaits. Playing on hard mode because my life already is."),
            (5, "promise", "Several ones beaten, but way more ahead", "5 promises kept. Dropping knowledge like a heavy textbook."),
            (10, "promise", "Ten ones, huh, or just two if you get it", "10 promises kept. Staring fear in the face like a deer admiring high beams."),
            (25, "promise", "Becoming invincible", "25 promises kept. Looking sharp like a freshly cut diamond."),
            (50, "promise", "Heavy sniper firepower", "50 promises kept. Cracking them as thick tempered glass."),
            (100, "promise", "Then, promise keeper it is", "100 promises kept. Crushing confidence casually like car crashes."),
            (200, "promise", "HTTP 200 OK", "200 promises kept. Looking sharp like a freshly sharpened guillotine."),
            (500, "promise", "At least halfway through", "500 promises kept. Delivering disappointment daily like doomsday."),
            (1000, "promise", "A thousand cuts", "1000+ promises kept. Wiping the lobby like a crime scene cleanup crew."),
        ],
    ),
    _family(
        "broken",
        "promises_broken",
        "promises",
        [
            (1, "broken-heart", "1 HP curse", "I broke my first promise here. But my best ability is liability."),
            (5, "broken-heart", "Fifth wheel", "5 promises broken. I have a lot of street smarts, mostly because I spend a lot of time standing on the street."),
            (10, "broken-heart", "10 IQ genius", "10 promises broken. I\u2019m super edumacated."),
            (25, "broken-heart", "25 to life", "25 promises broken. At least Mom says I'm the most beautiful in a distorted mirror."),
            (50, "broken-heart", "Taking Roman L", "50 promises broken. The doctors said my IQ was in the top 90%."),
            (100, "broken-heart", "Way over the hill", "100 promises broken. I own two matching socks. At the same time."),
            (200, "broken-heart", "I cannot trust my past self", "200 promises broken. I drink water every single day. Basically an athlete."),
            (500, "broken-heart", "Disaster artist", "500 promises broken. I\u2019m famously fast at figuring out facts and reading my own mind."),
            (1000, "broken-heart", "M for Mendacious", "1000+ promises broken. This time I prefer binary numbering. At least I have a lot of money in the bank, like three or four digits."),
        ],
    ),
    _family(
        "completed",
        "completed",
        "games",
        [
            (1, "prize-1", "Off to a good start!", "The first game is beaten. Certified L-Giver."),
            (5, "laurel-wreath", "Pentakill", "5 games beaten. Failing upwards like a mid-level manager."),
            (25, "bronze-medal", "Quarter or the classic arcade token cost", "25 games beaten. Ghosting my responsibilities like I\u2019m haunting an abandoned orphanage."),
            (50, "silver-medal", "50/50", "50 games beaten. Crushing my goals like my soul under late-stage capitalism."),
            (100, "gold-medal", "Water boils at 100, but I got cooked way sooner", "100 games beaten. Slaying them like a Victorian child with a mild cough."),
            (200, "champion", "200% completion", "200 games beaten. Making them rage-quit like a mid-life crisis."),
            (500, "mythology", "500 Megatons", "500+ games beaten. Leaving them speechless like a sudden power outage on life support."),
        ],
    ),
    _family(
        "library",
        "library",
        "games",
        [
            (1, "prize-100", "The first step is halfway", "I finally got my first game. Killing it today. Mostly just my own will to live, though."),
            (25, "coins", "25-Killstreak", "25 games in the library. Aging like fine milk in a hot car."),
            (50, "dollar-64", "A coin flip", "50 games in the library. Managing misery like a master mortician."),
            (100, "dollar-banknote", "Full HP", "100 games in the library. Manifesting success like a pyramid scheme recruiter in your DMs."),
            (250, "gold-bars", "How much time will it take?", "250 games in the library. Protecting my peace like a medieval warlord burning his own bridges."),
            (500, "dollar-100", "A man without outside life", "500 games in the library. Allowing toxicity into my life like a Victorian wallpaper manufacturer."),
        ],
    ),
    _family(
        "wishlist",
        "wishlist",
        "games",
        [
            (1, "dream", "Ready Player One", "The first game in the wishlist. I need to dream bigger! Turning my wildest dreams into cold, hard, billable nightmares."),
            (10, "sparkling", "Ten out of ten", "10 games in the wishlist. I'm only starting dreaming. Sleeping like a baby, waking up every two hours screaming in existential dread."),
            (25, "dreaming-in-bed", "PAL video rate", "25 games in the wishlist. I need to keep dreaming. Synergizing my bad decisions like a Fortune 500 CEO."),
            (50, "genie-lamp", "Critical mix-up", "50 games in the wishlist. Dreaming hardening. Chasing my dreams like a stray dog chasing a speeding ambulance."),
            (100, "dream-catcher", "Sky is the limit", "100 games in the wishlist. I need to slow down dreaming. Crushing my dreams early so life doesn't get the satisfaction of doing it for me."),
            (200, "unicorn", "Now I will believe that there are unicorns\u2026", "200 games in the wishlist. These dreams are already over the fence. Monetizing my trauma like a true thought leader."),
            (500, "moon", "To the Moon and back", "500 games in the wishlist. Dreaming is good, but it is time to get back to Earth. Testing everyone\u2019s patience like a faulty carbon monoxide detector."),
            (1000, "buzz-lightyear", "To infinity and beyond!", "1000+ games in the wishlist. There is nobody left who believes I'll get them, only me. Making my sleep paralysis demon file for emotional damages."),
        ],
    ),
    _years(),
    # A game for small children beaten (service.YOUNG_PEGI).
    # Counted from the stored age ratings; routers/library.py also awards it at the moment of completion for a game whose card was never opened.
    # The picture is a stand-in (a copy of the doll) until the owner draws the rattle: replace rattle.png, nothing else.
    _family(
        "rattle",
        "completed_young",
        None,
        [(1, "rattle", "Can I play, Mommy?", "A game rated PEGI 3 or 7 is beaten. Finally, a fair fight: me against a difficulty curve built for a seven-year-old.")],
    ),
    # The badges below are handed out by an event, not by a count: `counter` is None and `service.grant` gives them (except the cooldown one, which counts presses).
    _family("first_pick", None, None, [(1, "jewel", "Do I really decide anything?", "Well, try it at least on some site.")]),
    _family("first_folder", None, None, [(1, "statue-of-liberty", "First drug try is always for free", "Amazing! I have inhabited a new addiction.")]),
    _family(
        "impatient",
        "cooldown_hits",
        None,
        [(COOLDOWN_HITS_FOR_BADGE, "joker-hat", "Yes, I'm special", "Apparently, patience is not my strongest side. Waiting for my big break like a skeleton in a waiting room.")],
    ),
    _family("konami", None, None, [(1, "nes", "Legends Never Die", "Try the infamous Konami code. Press F to pay respect.")]),
    # Honour and dishonour (service.dishonour, service.refresh): the first is earned by keeping promises and never cheating, the second by taking a kept promise back,
    # the third only by falling after being chosen.
    _family(
        "chosen_one",
        None,
        None,
        [
            (
                1,
                "crown",
                "The Chosen One",
                'All challenges have been beaten! God looked down at me, whispered, "You are my strongest soldier, chosen to endure great trials," and I immediately replied, "Put me back. Pick someone else."',
            )
        ],
    ),
    _family(
        "dishonor",
        None,
        None,
        [
            (
                1,
                "fraud",
                "Et tu, Brute?",
                'You have betrayed the trust of those who do not know you. "Every betrayal is just a free masterclass in how to lower your expectations for the next person."',
            )
        ],
    ),
    _family(
        "deceived",
        None,
        None,
        [
            (
                1,
                "vader",
                "I was the more deceived",
                "You were the Chosen One! It was said that you would destroy the Sith, not join them! Bring balance to the Force, not leave it in darkness!",
            )
        ],
    ),
)

BY_KEY: dict[str, Family] = {family.key: family for family in FAMILIES}