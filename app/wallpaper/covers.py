"""Downloading game cover art for the wallpaper.

Derived from the standalone download_covers.py. What changed for the app:

- Keyed by appid, not game name.
  The app already stores each user's appids, so the Store-search-by-name step
  (one extra request per game, and a source of wrong-title matches such as "Doom" -> some other Doom) is gone.
- Covers are fetched concurrently (bounded) and only as many as the wallpaper needs, instead of everything in a list.
- Nothing is written to disk. Each cover is decoded, shrunk to the size the collage uses and kept in memory only for the duration of one render;
  the caller persists only the finished wallpaper.
  (Whether stored copies of cover art would be allowed is an open legal question - see docs/ARCHITECTURE.md,
  section 7 - and not caching also avoids having to answer it.)
- Images are decoded and resized in worker threads so the event loop keeps serving other users.
"""

from __future__ import annotations

import asyncio
import io
import random
from collections.abc import Iterable, Sequence

import httpx
from PIL import Image, UnidentifiedImageError

# Steam's portrait "library" art.
# The 1x file (600x900) is plenty for covers drawn ~300 px tall; the 2x file (1200x1800) is the fallback in case a game only has that one.
# Both are tried in this order.
# NOTE:
# this URL pattern was taken from the standalone script and the 1x filename was not verified from the sandbox this was written in - confirm it against a few real appids.
COVER_URL = "https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/{filename}"
COVER_FILENAMES = ("library_600x900.jpg", "library_600x900_2x.jpg")
# A real cover is far bigger than this.
# Anything tiny is an error page or placeholder, not art.
# (Heuristic: the standalone script used 10 kB for the 2x files; this is lower because the 1x files are smaller.)
MIN_COVER_BYTES = 3_000
REQUEST_TIMEOUT = 20.0
USER_AGENT = "VideogamesRandomizer/0.1 (wallpaper generator)"


def pick_appids(appids: Iterable[int], count: int, seed: int) -> list[int]:
    """Choose up to `count` appids at random (deterministic for a seed).
    A library of thousands is sampled, not downloaded in full."""
    unique = sorted(set(appids))  # sorted first so the same seed gives the same sample regardless of input order
    return random.Random(seed).sample(unique, min(count, len(unique)))


def _decode(data: bytes, target_height: int) -> Image.Image | None:
    """Decode image bytes and shrink to at most target_height tall (never enlarging).
    None if it isn't a usable image."""
    try:
        image = Image.open(io.BytesIO(data))
        image.draft("RGB", (image.width, target_height))  # lets the JPEG decoder skip work when much larger than needed
        image = image.convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError):
        return None
    if image.height > target_height:
        image = image.resize((max(1, round(image.width * target_height / image.height)), target_height), Image.Resampling.LANCZOS)
    return image


async def _fetch_one(client: httpx.AsyncClient, appid: int, target_height: int) -> Image.Image | None:
    for filename in COVER_FILENAMES:
        try:
            response = await client.get(COVER_URL.format(appid=appid, filename=filename))
        except httpx.HTTPError:
            continue
        if response.status_code == 200 and len(response.content) >= MIN_COVER_BYTES:
            image = await asyncio.to_thread(_decode, response.content, target_height)
            if image is not None:
                return image
    return None


async def fetch_covers(
    appids: Sequence[int],
    *,
    target_height: int,
    concurrency: int = 8,
    client: httpx.AsyncClient | None = None,
) -> list[Image.Image]:
    """Download covers for the given appids; games without usable art are silently skipped, so the result may be shorter.

    `client` exists for tests (pass one built on httpx.MockTransport); normally leave it None.
    """
    gate = asyncio.Semaphore(concurrency)  # polite to Steam's CDN, and bounds how many images are in flight at once

    async def bounded(shared: httpx.AsyncClient, appid: int) -> Image.Image | None:
        async with gate:
            return await _fetch_one(shared, appid, target_height)

    if client is not None:
        results = await asyncio.gather(*(bounded(client, appid) for appid in appids))
    else:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT, headers={"User-Agent": USER_AGENT}) as owned:
            results = await asyncio.gather(*(bounded(owned, appid) for appid in appids))
    return [image for image in results if image is not None]