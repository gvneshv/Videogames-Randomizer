"""Folder endpoints: a person's own named groups of games (models.Folder).

Everything here is JSON for the library page's script, like /games/completed, and everything is the signed-in person's own:
an id that belongs to someone else answers 404, exactly as an id that does not exist does, so the answer never confirms that another person has a folder.
A refused request is an HTTP error whose `detail` is the short code from `crud.FolderError`; the page turns that into words (the texts live in the templates).

Hiding a game does not touch its folders (docs/ARCHITECTURE.md, section 8): the folder views leave hidden games out and show them again when they come back.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.config import settings
from app.achievements import service as achievements
from app.db import crud
from app.db.session import get_db, run_db
from app.ratelimit import FOLDERS_LIMIT, limiter
from app.routers.common import CurrentSteamId

router = APIRouter()

# FolderError.code -> HTTP status. Bad input is 422, "that would clash with something that exists" is 409, an id that is not theirs is 404.
_STATUS = {
    "name_empty": 422,
    "name_too_long": 422,
    "name_invalid": 422,
    "name_taken": 409,
    "limit_reached": 409,
    "not_found": 404,
}


class FolderName(BaseModel):
    """A folder's name as typed.
    Tidied and checked by crud, not here: one set of rules for every way in."""

    name: str


class FolderMembers(BaseModel):
    """Games to put into a folder and/or take out of it.
    An appid in both lists is taken out (`remove` wins), like `unhide` in /games/hidden."""

    add: list[int] = []
    remove: list[int] = []


def _refuse(error: crud.FolderError) -> HTTPException:
    return HTTPException(status_code=_STATUS.get(error.code, 400), detail=error.code)


def _require_login(steamid: str | None) -> str:
    if steamid is None:
        raise HTTPException(status_code=401, detail="Not logged in")
    return steamid


@router.get("/folders")
@limiter.limit(FOLDERS_LIMIT)
async def list_folders(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """The person's folders, by name, each with how many visible games it holds, and the cap."""
    owner = _require_login(steamid)
    folders = await run_db(crud.get_folders, db, owner)
    return {"folders": [{"id": folder.id, "name": folder.name, "count": folder.game_count} for folder in folders], "max": settings.max_folders_per_user}


@router.post("/folders", status_code=201)
@limiter.limit(FOLDERS_LIMIT)
async def create_folder(request: Request, body: FolderName, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """Make a folder."""
    owner = _require_login(steamid)
    try:
        folder = await run_db(crud.create_folder, db, owner, body.name, max_folders=settings.max_folders_per_user)
    except crud.FolderError as error:
        raise _refuse(error) from None
    await run_db(achievements.grant, db, owner, "first_folder")  # "First drug try is always for free"; a no-op after the first
    return {"id": folder.id, "name": folder.name}


@router.post("/folders/{folder_id}/rename")
@limiter.limit(FOLDERS_LIMIT)
async def rename_folder(request: Request, folder_id: int, body: FolderName, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """Rename a folder."""
    owner = _require_login(steamid)
    try:
        folder = await run_db(crud.rename_folder, db, owner, folder_id, body.name)
    except crud.FolderError as error:
        raise _refuse(error) from None
    return {"id": folder.id, "name": folder.name}


@router.post("/folders/{folder_id}/delete")
@limiter.limit(FOLDERS_LIMIT)
async def delete_folder(request: Request, folder_id: int, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """Delete a folder.
    The games in it stay in the library.
    POST rather than DELETE, like the other changes here: the page sends forms and JSON the same way everywhere."""
    owner = _require_login(steamid)
    if not await run_db(crud.delete_folder, db, owner, folder_id):
        raise _refuse(crud.FolderError("not_found"))
    return {"deleted": True}


@router.get("/folders/{folder_id}/games")
@limiter.limit(FOLDERS_LIMIT)
async def folder_games(request: Request, folder_id: int, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """The visible games in one folder, by name."""
    owner = _require_login(steamid)
    games = await run_db(crud.get_folder_games, db, owner, folder_id)
    if games is None:
        raise _refuse(crud.FolderError("not_found"))
    return {"games": [{"appid": game.appid, "name": game.name} for game in games]}


@router.get("/games/in-folders")
@limiter.limit(FOLDERS_LIMIT)
async def games_in_folders(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """The appids of the person's games that are in at least one folder: what the folder buttons on the library rows are coloured by.
    folders.js asks again after every change it made, so the buttons follow the folders without a page reload."""
    owner = _require_login(steamid)
    return {"appids": sorted(await run_db(crud.get_games_in_folders, db, owner))}


@router.get("/games/{appid}/folders")
@limiter.limit(FOLDERS_LIMIT)
async def game_folders(request: Request, appid: int, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """The ids of the person's folders that hold this game: what the folder picker on a library row ticks when it opens.
    An empty list for a game that is in no folder (and for one the person does not own, which tells them nothing they did not know)."""
    owner = _require_login(steamid)
    return {"folder_ids": await run_db(crud.get_game_folder_ids, db, owner, appid)}


@router.post("/folders/{folder_id}/games")
@limiter.limit(FOLDERS_LIMIT)
async def update_folder_games(request: Request, folder_id: int, body: FolderMembers, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """Put games into a folder and/or take them out. Games the person does not own are ignored."""
    owner = _require_login(steamid)
    try:
        removing = set(body.remove)
        removed = await run_db(crud.set_folder_members, db, owner, folder_id, body.remove, False)
        added = await run_db(crud.set_folder_members, db, owner, folder_id, [appid for appid in body.add if appid not in removing], True)
    except crud.FolderError as error:
        raise _refuse(error) from None
    return {"added": added, "removed": removed}
