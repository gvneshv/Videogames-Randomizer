"""Picks a random game from a list.

MVP uses Python's standard `random` module, as intended.
Kept in its own module so a future alternative implementation
(e.g. seeded by an external entropy source, for the "provably fair" side experiment mentioned in planning) can be swapped in later without touching call sites.
"""

import random

from app.steam_client import Game


def pick_random_game(games: list[Game]) -> Game:
    if not games:
        raise ValueError("Can't pick a game from an empty list")
    return random.choice(games)
