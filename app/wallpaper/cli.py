"""Developer tool: build a wallpaper from the command line, to try the generator on a real library before the web feature exists.

    poetry run python -m app.wallpaper.cli --steamid 7656119... --size 3840x2160 --out wallpaper.jpg
    poetry run python -m app.wallpaper.cli --appids 220,400,620 --size 1920x1080

--steamid reads that user's games from the app's database (so they must have fetched their library in the app first)
--appids takes an explicit list.
Needs network access to Steam's CDN.
Use --seed to get a different layout from the same games.
"""

from __future__ import annotations

import argparse
import asyncio
import random
import sys
import time
from pathlib import Path

from app.db import crud
from app.db.session import SessionLocal
from app.wallpaper.job import NoCoversError, build_wallpaper


def _parse_size(text: str) -> tuple[int, int]:
    try:
        width, height = (int(part) for part in text.lower().split("x"))
        return width, height
    except ValueError:
        raise argparse.ArgumentTypeError(f"size must look like 3840x2160, got {text!r}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--steamid", help="build from this user's games in the database")
    source.add_argument("--appids", help="comma-separated Steam appids")
    parser.add_argument("--size", type=_parse_size, default=(1920, 1080), help="WIDTHxHEIGHT (default 1920x1080; clamped to the app's limits)")
    parser.add_argument("--seed", type=int, default=None, help="layout seed (default: random)")
    parser.add_argument("--out", type=Path, default=Path("wallpaper.jpg"))
    args = parser.parse_args()

    if args.steamid:
        with SessionLocal() as db:
            appids = [game.appid for game, _included in crud.get_user_library(db, args.steamid)]
        if not appids:
            print(f"No games stored for {args.steamid}. Log in and use 'Fetch my games' first.", file=sys.stderr)
            return 1
    else:
        appids = [int(part) for part in args.appids.split(",") if part.strip()]

    width, height = args.size
    seed = args.seed if args.seed is not None else random.randrange(2**31)
    started = time.perf_counter()
    try:
        data = asyncio.run(build_wallpaper(appids, width, height, seed))
    except NoCoversError as error:
        print(f"Failed: {error}", file=sys.stderr)
        return 1

    args.out.write_bytes(data)
    print(f"Wrote {args.out} ({len(data) / 1e6:.2f} MB) from {len(appids)} games in {time.perf_counter() - started:.1f}s, seed {seed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())