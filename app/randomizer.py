"""Picks a random game from a list.

MVP uses Python's standard `random` module, as intended.
Kept in its own module so a future alternative implementation
(e.g. seeded by an external entropy source, for the "provably fair" side experiment mentioned in planning) can be swapped in later without touching call sites.
"""

import random
from collections.abc import Sequence
from typing import TypeVar

# Generic on purpose: callers pass app.db.models.Game rows (from the DB) while tests and the Steam client use app.steam.client.Game.
# Two unrelated classes share that name, so annotating a concrete one made type checkers reject the real call in main.py.
T = TypeVar("T")


def pick_random_game(games: Sequence[T]) -> T:
    if not games:
        raise ValueError("Can't pick a game from an empty list")
    return random.choice(games)