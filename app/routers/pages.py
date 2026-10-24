"""The pages a person looks at: the index (library panel + main panel) and the random pick.

Slice 4 made the index a panel layout: the library list beside the main panel, with search and select/deselect all,
and the user's Steam display name instead of the raw SteamID.
"""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.db import crud
from app.db.session import get_db
from app.randomizer import pick_random_game
from app.ratelimit import RANDOMIZE_LIMIT, limiter
from app.routers.common import CurrentSteamId, templates

router = APIRouter()

# Messages shown as a dialog on the index page (templates/index.html),
# selected by the `?notice=` query parameter that /games/refresh and the login callback redirect with
# (see routers/library.py and routers/auth.py).
# A whitelist (never echoing the parameter back) so a crafted link can only ever show one of our own messages.
NOTICES = {"sync_cooldown", "sync_busy", "steam_unavailable", "login_failed"}


def notice_from_query(request: Request) -> dict:
    """Template context for the `?notice=` / `?wait=` query parameters (see NOTICES).
    Unknown values are ignored."""
    notice = request.query_params.get("notice")
    try:
        wait_minutes = min(max(int(request.query_params.get("wait", "1")), 1), 24 * 60)
    except ValueError:
        wait_minutes = 1
    return {"notice": notice if notice in NOTICES else None, "wait_minutes": wait_minutes}


async def index_context(db: Session, steamid: str | None) -> dict:
    """Template context shared by every response that renders index.html.

    The randomize error path needs the full library too: if the user has unticked everything,
    the page that says "nothing to pick from" must still show the checklist, or they'd have no way to fix it.
    """
    library = []
    display_name = None
    if steamid:
        library = await run_in_threadpool(crud.get_user_library, db, steamid)
        display_name = await run_in_threadpool(crud.get_persona_name, db, steamid)
    return {
        "steamid": steamid,
        "display_name": display_name,
        "library": library,
        "game_count": len(library),
        "included_count": sum(1 for _, included in library if included),
    }


@router.get("/", response_class=HTMLResponse)
async def index(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    context = await index_context(db, steamid)
    return templates.TemplateResponse(request, "index.html", {**context, **notice_from_query(request)})


@router.post("/randomize", response_class=HTMLResponse)
@limiter.limit(RANDOMIZE_LIMIT)
async def randomize(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    games = []
    if steamid:
        games = await run_in_threadpool(crud.get_user_games, db, steamid, included_only=True)

    if not games:
        context = await index_context(db, steamid)
        # "no_games": nothing synced yet.
        # "none_included": games exist but every one is unticked.
        error = "none_included" if context["game_count"] else "no_games"
        return templates.TemplateResponse(request, "index.html", {**context, "error": error})

    chosen = pick_random_game(games)
    return templates.TemplateResponse(request, "result.html", {"game": chosen})