"""The card's content warnings (spiders, snakes, bugs), from DoesTheDogDie.com.

`logic` holds the pure rules (matching a game to an item there, turning vote counts into a badge), `client` talks to their API,
and `purge_stale` is the operator command that deletes what we may no longer keep.
docs/ARCHITECTURE.md, section 9, has the terms this code is written around.
"""
