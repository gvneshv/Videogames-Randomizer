"""Wishlist endpoints: tick games for "Next I'm buying", pick one, refresh old prices, and the "Bought" button.

All JSON, for the wishlist panel's script (like routers/folders.py), and all about the signed-in person only.
A refused request is an HTTP error whose `detail` is a short code; the page turns it into words (the texts live in the templates).

What this is not: there is no hide and no Steam-side removal.
The wishlist is a copy of what Steam lists (models.WishlistGame), refreshed only by "Fetch my games" (routers/library.py, which fetches it together with the library),
and Steam's own wishlist cannot be changed from here.
The panel itself is rendered into the page (routers/pages.py), so there is no endpoint that lists it.
Hiding a library game does not touch it (docs/ARCHITECTURE.md, section 8).

Steam is called from two places here:
"Bought" (the library again), through the same per-person cooldown as "Fetch my games",
and the price refresh, which asks only about games whose stored price is old (crud.claim_stale_prices).
Each has its own per-process slots; a per-address limit (app/ratelimit.py) sits in front.
"""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.config import settings
from app.achievements import service as achievements
from app.db import crud
from app.db.session import get_db, run_db
from app.randomizer import pick_random_game
from app.ratelimit import WISHLIST_FETCH_LIMIT, WISHLIST_LIMIT, limiter
from app.routers.common import CurrentSteamId, price_parts
from app.steam.client import SteamUnavailableError, get_owned_games, get_store_items

router = APIRouter()

# At most this many "Bought" calls to Steam run at once in THIS worker process
# (the same size as the library's, but a pool of its own: routers do not import each other, and "Bought" should not be refused because libraries are syncing).
# Per process, like Settings.max_concurrent_syncs.
_slots = asyncio.Semaphore(settings.max_concurrent_syncs)
# And the same again for price refreshes, which run in the background of a page view and must never make a "Bought" the person pressed wait or fail.
_price_slots = asyncio.Semaphore(settings.max_concurrent_syncs)


class WishlistTicks(BaseModel):
    """The panel's tick changes: appids to tick and to untick (`untick` wins if an appid is in both, like `exclude` in /games/inclusion)."""

    tick: list[int] = []
    untick: list[int] = []


class BoughtGame(BaseModel):
    """The "Bought" button's request: the wishlist game the person says they bought."""

    appid: int


def _require_login(steamid: str | None) -> str:
    if steamid is None:
        raise HTTPException(status_code=401, detail="Not logged in")
    return steamid


def _cooldown(retry_after: int) -> JSONResponse:
    """429 for a person who has to wait: the code, the seconds (also as the standard header), and nothing else."""
    return JSONResponse({"detail": "cooldown", "retry_after": retry_after}, status_code=429, headers={"Retry-After": str(retry_after)})


@router.post("/wishlist/ticks")
@limiter.limit(WISHLIST_LIMIT)
async def update_wishlist_ticks(request: Request, changes: WishlistTicks, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """Tick and untick wishlist games, for "Next I'm buying".
    Returns how many are ticked now, from the source of truth, like /games/inclusion."""
    owner = _require_login(steamid)
    untick = set(changes.untick)
    updated = await run_db(crud.set_wishlist_ticks, db, owner, [appid for appid in changes.tick if appid not in untick], True)
    updated += await run_db(crud.set_wishlist_ticks, db, owner, changes.untick, False)
    pool = await run_db(crud.get_wishlist_pick_pool, db, owner)
    return {"updated": updated, "pick_pool": len(pool)}


@router.post("/wishlist/prices")
@limiter.limit(WISHLIST_FETCH_LIMIT)
async def refresh_wishlist_prices(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """Ask Steam about the prices that have grown old, and answer with what every wishlist row should now show.

    The page calls this after it has rendered, when it rendered at least one old price,
    so opening the page never waits on Steam and a sale that started since the last fetch shows up by itself.
    It says nothing on screen if it fails: the old prices simply stay.
    A POST because it writes.
    503 `busy` when this process has enough refreshes running, 503 `steam_unavailable` when Steam does not answer
    (the games are released, so the next page load tries again).
    """
    owner = _require_login(steamid)
    if _price_slots.locked():
        raise HTTPException(status_code=503, detail="busy")
    async with _price_slots:
        claim = await run_db(crud.claim_stale_prices, db, owner)
        if claim.previous:
            try:
                items = await get_store_items(list(claim.previous))
                await run_db(crud.store_prices, db, claim, items)
            except SteamUnavailableError:
                await run_db(crud.release_price_claim, db, claim)
                raise HTTPException(status_code=503, detail="steam_unavailable") from None
            except Exception:
                await run_db(crud.release_price_claim, db, claim)
                raise
    games = await run_db(crud.get_wishlist_games, db, owner)
    return {
        "games": [
            {"appid": game.appid, **price_parts(game.price_usd_cents, game.price_original_usd_cents, game.price_discount_pct, game.price_discount_ends_at)}
            for game in games
        ]
    }


@router.post("/wishlist/pick")
@limiter.limit(WISHLIST_LIMIT)
async def pick_next_purchase(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """"Next I'm buying": one ticked wishlist game at random.
    404 `wishlist_empty` if there is no wishlist yet, 404 `none_ticked` if every game is unticked."""
    owner = _require_login(steamid)
    pool = await run_db(crud.get_wishlist_pick_pool, db, owner)
    if not pool:
        has_games = bool(await run_db(crud.get_wishlist_games, db, owner))
        raise HTTPException(status_code=404, detail="none_ticked" if has_games else "wishlist_empty")
    chosen = pick_random_game(pool)
    await run_db(achievements.grant, db, owner, "first_pick")  # any pick counts, the library's or the wishlist's
    shown = price_parts(chosen.price_usd_cents, chosen.price_original_usd_cents, chosen.price_discount_pct, chosen.price_discount_ends_at)
    return {"appid": chosen.appid, "name": chosen.name, "price_usd_cents": chosen.price_usd_cents, "price": shown["price"]}


@router.post("/wishlist/bought")
@limiter.limit(WISHLIST_FETCH_LIMIT)
async def mark_bought(request: Request, body: BoughtGame, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """The "Bought" button: check that the game is really in the library now, and only then take it off the wishlist.

    If the library already holds the game (a fetch since the purchase, or it is hidden: still owned), no call to Steam is made.
    Otherwise the library is fetched again through the same per-person cooldown as "Fetch my games" (429 `cooldown`),
    and merged like that button does (new games added, games Steam no longer lists hidden, with the same guards), because the point is a library that is up to date.
    `bought` is false when the game is still missing: Steam can take a moment to show a purchase, and the page tells the person to double-check on Steam.
    A game that is not on the person's wishlist is a 404, whoever it belongs to.
    """
    owner = _require_login(steamid)
    if not await run_db(crud.is_on_wishlist, db, owner, body.appid):
        raise HTTPException(status_code=404, detail="not_found")

    hidden, skipped = 0, None
    if not await run_db(crud.owns_game, db, owner, body.appid):
        if _slots.locked():
            raise HTTPException(status_code=503, detail="busy")
        async with _slots:
            claim = await run_db(crud.claim_sync, db, owner, settings.sync_cooldown_seconds)
            if not claim.granted:
                return _cooldown(claim.retry_after)
            try:
                owned_games = await get_owned_games(owner, settings.steam_api_key)
                result = await run_db(
                    crud.sync_library,
                    db,
                    owner,
                    owned_games,
                    max_share=settings.sync_hide_max_share,
                    free_allowance=settings.sync_hide_free_allowance,
                )
            except SteamUnavailableError:
                await run_db(crud.release_sync_claim, db, owner, claim)
                raise HTTPException(status_code=503, detail="steam_unavailable") from None
            except Exception:
                await run_db(crud.release_sync_claim, db, owner, claim)
                raise
        hidden, skipped = result.hidden, result.skipped
        if not await run_db(crud.owns_game, db, owner, body.appid):
            return {"bought": False, "hidden": hidden, "skipped": skipped}

    await run_db(crud.remove_from_wishlist, db, owner, body.appid)
    return {"bought": True, "hidden": hidden, "skipped": skipped}
