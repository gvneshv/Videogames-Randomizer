"""The achievements the page shows: what the person has earned, which notices are still to be shown, and the Konami claim.

All three need a login (401 otherwise).
The page's script (static/js/achievements.js) asks `GET /achievements` when it loads and again after any change it made,
so a count that crossed a step is noticed within a moment of the action (app/achievements/service.py says why that is enough).
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.achievements import service
from app.db.session import get_db, run_db
from app.ratelimit import ACHIEVEMENTS_LIMIT, KONAMI_LIMIT, limiter
from app.routers.common import CurrentSteamId

router = APIRouter()


class Seen(BaseModel):
    """The badges whose notice the page has just shown.
    At most as many keys as there are badges; unknown ones are ignored."""

    keys: list[str] = Field(default_factory=list, max_length=32)


def _require_login(steamid: str | None) -> str:
    if steamid is None:
        raise HTTPException(status_code=401, detail="Not logged in")
    return steamid


def _refresh_and_describe(db: Session, steamid: str) -> list[dict]:
    values = service.refresh(db, steamid)
    return service.describe(db, steamid, values)


@router.get("/achievements")
@limiter.limit(ACHIEVEMENTS_LIMIT)
async def list_achievements(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """Everything the person has earned, in catalogue order, after awarding whatever their counters now add up to.
    `new` marks a badge whose notice has not been shown yet
    (it is cleared by `POST /achievements/seen`, not by this read, so a reload that loses the answer shows it again)."""
    owner = _require_login(steamid)
    return {"achievements": await run_db(_refresh_and_describe, db, owner)}


@router.post("/achievements/seen")
@limiter.limit(ACHIEVEMENTS_LIMIT)
async def mark_seen(request: Request, body: Seen, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """The page has shown the notices for these badges: do not show them again."""
    owner = _require_login(steamid)
    return {"marked": await run_db(service.mark_seen, db, owner, body.keys)}


@router.post("/achievements/konami")
@limiter.limit(KONAMI_LIMIT)
async def claim_konami(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """The person entered the Konami code in this browser.
    The code is checked in the browser (static/js/konami.js), so this is a claim and nothing here can verify it:
    the badge is a joke and unlocks nothing that matters, which is why trusting the browser is fine.
    Asking twice changes nothing."""
    owner = _require_login(steamid)
    return {"new": await run_db(service.grant, db, owner, "konami")}
