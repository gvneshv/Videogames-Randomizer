"""The card's content warnings: `POST /games/{appid}/content-flags`, pressed by the person (never fetched on its own).

Why a button and not part of `GET /games/{appid}/details`: every card opening would otherwise cost a request to DoesTheDogDie,
whose free tier is 30 a minute for the whole server, and most people never look at the warnings.
A press costs at most three requests, and only when no copy younger than `logic.FLAGS_MAX_AGE_DAYS` is stored.
The same copy is also included in the details answer (`service.flags_for_details`), so a card opened later already shows it.

The feature is off without `DOESTHEDOGDIE_API_KEY`: the details answer says `enabled: false` and this endpoint is a 404 `disabled`.
Like the details, it is only for the person's own library and wishlist (a limit on what an account can make us fetch; the data itself is public).
Only the game's name and release year are sent to DoesTheDogDie, see app/doesthedogdie/client.py.
401 not signed in, 404 `not_found` / `disabled`, 503 `unavailable` (their site did not answer, or our own cap on requests to it is used up: try again later).
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.db import crud
from app.db.session import get_db, run_db
from app.doesthedogdie import client
from app.doesthedogdie.service import answer, cutoff, stored_copy
from app.ratelimit import CONTENT_FLAGS_LIMIT, limiter
from app.routers.common import CurrentSteamId

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post("/games/{appid}/content-flags")
@limiter.limit(CONTENT_FLAGS_LIMIT)
async def check_content_flags(request: Request, appid: int, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    if steamid is None:
        raise HTTPException(status_code=401, detail="Not logged in")
    if not client.enabled():
        raise HTTPException(status_code=404, detail="disabled")
    if not (await run_db(crud.owns_game, db, steamid, appid) or await run_db(crud.is_on_wishlist, db, steamid, appid)):
        raise HTTPException(status_code=404, detail="not_found")
    stored = await run_db(stored_copy, db, appid)
    if stored is not None:
        return answer(stored)
    name = await run_db(crud.get_game_name, db, appid)
    if not name:
        raise HTTPException(status_code=404, detail="not_found")
    details = await run_db(crud.get_game_details, db, appid)
    year = details.release_date.year if details is not None and details.release_date else None
    try:
        found = await client.look_up(name, year)
    except client.ContentFlagsUnavailable as error:
        logger.warning("DoesTheDogDie lookup for app %s failed: %s", appid, error)
        raise HTTPException(status_code=503, detail="unavailable") from None
    votes = {topic_id: (v.yes, v.no) for topic_id, v in found.votes.items()}
    await run_db(crud.save_content_flags, db, appid, votes, found.item_id)
    # Their terms limit how long a copy may be kept.
    # The card already ignores an old one; this also deletes the old ones of every game whenever anyone presses the button,
    # so the table cannot hold a stale copy for long while the feature is in use (`python -m app.doesthedogdie.purge_stale`, run daily, covers the quiet periods).
    await run_db(crud.delete_stale_content_flags, db, cutoff())
    return answer(crud.StoredFlags(votes, listed=found.item_id is not None, item_id=found.item_id))