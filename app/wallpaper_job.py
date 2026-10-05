"""One end-to-end wallpaper build: choose covers -> download -> render -> encode.

This is the single entry point the web layer will call
(the endpoint, background execution, consent check, per-user storage and rate limiting are NOT here yet - they belong to the next step).
It is deliberately free of any request/session/database types.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

from app import covers, wallpaper


class NoCoversError(Exception):
    """None of the chosen games had downloadable cover art, so there is nothing to build a wallpaper from."""


# Rendering is CPU- and memory-heavy (a 4K render peaks around 0.2 GB), so builds run one at a time per process.
# A second request waits its turn instead of multiplying the memory use.
# With several uvicorn workers the limit is per worker.
_RENDER_SLOT = asyncio.Semaphore(1)


async def build_wallpaper(appids: Sequence[int], width: int, height: int, seed: int) -> bytes:
    """Build a wallpaper for these games at (about) this screen size and return it as JPEG bytes.

    `width`/`height` are untrusted browser values and are clamped.
    Raises NoCoversError if no cover could be fetched.
    """
    size = wallpaper.clamp_size(width, height)
    chosen = covers.pick_appids(appids, wallpaper.slots_needed(*size), seed)

    async with _RENDER_SLOT:
        images = await covers.fetch_covers(chosen, target_height=round(wallpaper.COVER_HEIGHT * (1 + wallpaper.SIZE_VARIATION)))
        if not images:
            raise NoCoversError(f"no cover art could be downloaded for {len(chosen)} chosen games")
        image = await asyncio.to_thread(wallpaper.render_wallpaper, images, *size, seed)
        return await asyncio.to_thread(wallpaper.encode_jpeg, image)