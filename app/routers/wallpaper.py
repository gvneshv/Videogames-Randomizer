"""A person's own wallpaper: make one, switch between it and the default background, download it.

The pieces that already existed (app/wallpaper/: engine, covers, job, storage) know nothing about requests; this is the web side:

- `POST /settings/wallpaper` builds one for the signed-in person from the games they own, at the size of their screen, and switches it on.
  The build runs INSIDE the request (a second or two of rendering plus the cover downloads, normally a few seconds),
  and the browser shows a "creating" message meanwhile (js/wallpaper-form.js).
  That is deliberately simpler than a background job with status polling: nothing is lost if the process restarts, and there is no job state to keep.
  The price is a ceiling: Nginx gives up on a request after 60 seconds (docker/nginx/snippets/proxy.conf),
  so `BUILD_DEADLINE_SECONDS` stops the build before that and the person gets a message instead of a bare 504.
- `POST /settings/wallpaper/use` switches between their wallpaper and the default background; the file stays either way.
- `GET /settings/wallpaper/download` hands the file over as a download.
- `GET /wallpaper.jpg` is the picture itself (the page background and the preview), for its owner only.
- `GET /wallpaper.css` is answered on EVERY page (base.html links it) and says which background this visitor has.
  The Content-Security-Policy forbids an inline `style=`, so a per-person background has to arrive as a stylesheet (app/security.py, app/static/css/app.css).
  For a visitor who is signed out, or who uses the default, it is an empty stylesheet.

Every route is the signed-in person's own: the SteamID comes from `current_steamid`, never from the address, so nobody can reach anyone else's file.
"""

import asyncio
import logging
import secrets
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.db import crud
from app.db.session import get_db, run_db
from app.ratelimit import WALLPAPER_LIMIT, limiter
from app.routers.common import CurrentSteamId
from app.wallpaper.job import NoCoversError, build_wallpaper
from app.wallpaper.storage import save_wallpaper, wallpaper_path, wallpaper_version

logger = logging.getLogger(__name__)
router = APIRouter()

#: The name the downloaded file gets.
DOWNLOAD_NAME = "videogames-randomizer-wallpaper.jpg"

#: Used when the browser sends no (or unreadable) screen size, for example with scripts switched off.
DEFAULT_SIZE = (1920, 1080)

#: Stop a build after this long. Nginx drops the request at 60 s, so this must stay below that.
BUILD_DEADLINE_SECONDS = 45.0

#: The forms here have two or three short fields; anything longer is not our form.
#  (FastAPI's `Form` would need the python-multipart package, see routers/account_settings.py.)
MAX_FORM_BYTES = 1024

#: People whose wallpaper is being built right now, so a second press (or a second tab) does not start a second build for the same person.
#  Per worker process, like the other in-memory guards (app/ratelimit.py): it stops the double click, which is its job.
_building: set[str] = set()


async def form_values(request: Request) -> dict[str, str]:
    """The fields of a plain urlencoded form, the first value of each; empty if the body is not one."""
    body = (await request.body())[:MAX_FORM_BYTES].decode("utf-8", errors="replace")
    return {name: values[0] for name, values in parse_qs(body).items()}


def requested_size(values: dict[str, str]) -> tuple[int, int]:
    """The screen size the browser reported, or DEFAULT_SIZE if either number is missing or not a positive whole number.
    Not trusted beyond that: `engine.clamp_size` bounds it before anything is allocated."""
    try:
        width, height = int(values["width"]), int(values["height"])
    except (KeyError, ValueError):
        return DEFAULT_SIZE
    return (width, height) if width > 0 and height > 0 else DEFAULT_SIZE


def back_to_settings(notice: str | None = None) -> RedirectResponse:
    return RedirectResponse("/settings" if notice is None else f"/settings?notice={notice}", status_code=303)


@router.get("/wallpaper.css")
async def wallpaper_css(request: Request, steamid: CurrentSteamId):
    """The stylesheet every page loads: this visitor's wallpaper as the background, or nothing.

    Never cached: it depends on who is asking and on a choice that can change between two pages.
    One `stat` of the file runs on the event loop; it is a metadata read of a local file, far cheaper than handing it to a thread.
    """
    version = wallpaper_version(steamid) if steamid is not None and getattr(request.state, "use_wallpaper", False) else None
    if version is None:
        css = "/* No wallpaper in use: the default background stays. */\n"
    else:
        # Same selector and specificity as the default in app.css, and linked after it, so this wins and everything keyed to data-bg="image" (themes.css) follows.
        css = f':root[data-bg="image"] {{ --bg-image: url("/wallpaper.jpg?v={version}"); }}\n'
    return Response(css, media_type="text/css", headers={"Cache-Control": "private, no-cache", "Vary": "Cookie"})


@router.get("/wallpaper.jpg")
async def wallpaper_image(steamid: CurrentSteamId):
    """The signed-in person's wallpaper.
    404 for everyone else, and for a person who has none: there is nothing to say about it.

    The address carries the file's version, so the browser may keep it for good (`immutable`): a new wallpaper has a new address.
    `private`: only that person's browser may keep it, never a shared cache.
    """
    if steamid is None or wallpaper_version(steamid) is None:
        raise HTTPException(status_code=404)
    return FileResponse(wallpaper_path(steamid), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000, immutable"})


@router.get("/settings/wallpaper/download")
async def download_wallpaper(steamid: CurrentSteamId):
    """The wallpaper as a file to save. Not cached anywhere: it is the person's own library, in picture form."""
    if steamid is None:
        return RedirectResponse("/", status_code=303)
    if wallpaper_version(steamid) is None:
        return back_to_settings()
    return FileResponse(
        wallpaper_path(steamid), media_type="image/jpeg", filename=DOWNLOAD_NAME, headers={"Cache-Control": "private, no-store"}
    )


@router.post("/settings/wallpaper/use")
async def use_wallpaper(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):
    """Switch between the person's wallpaper (`use=1`) and the default background (`use=0`).
    Anything else changes nothing.
    Asking for the wallpaper when there is none changes nothing either."""
    if steamid is None:
        return RedirectResponse("/", status_code=303)
    choice = (await form_values(request)).get("use")
    if choice == "0" or (choice == "1" and wallpaper_version(steamid) is not None):
        await run_db(crud.set_use_wallpaper, db, steamid, choice == "1")
    return back_to_settings()


@router.post("/settings/wallpaper")
@limiter.limit(WALLPAPER_LIMIT)
async def create_wallpaper(request: Request, steamid: CurrentSteamId, db: Session = Depends(get_db)):  # `request`: see app/ratelimit.py
    """Build the signed-in person's wallpaper from the games they own, store it (replacing the old one) and switch it on.

    Failures change nothing: the old wallpaper, if any, stays, and the person lands back on the settings with a message (`?notice=`).
    """
    if steamid is None:
        return RedirectResponse("/", status_code=303)
    width, height = requested_size(await form_values(request))
    if steamid in _building:
        return back_to_settings("wallpaper_busy")
    _building.add(steamid)
    try:
        appids = await run_db(crud.get_owned_appids, db, steamid)
        if not appids:
            return back_to_settings("wallpaper_no_games")
        try:
            data = await asyncio.wait_for(build_wallpaper(appids, width, height, secrets.randbits(31)), BUILD_DEADLINE_SECONDS)
        except NoCoversError:
            logger.warning("Wallpaper not built: no cover art could be downloaded")
            return back_to_settings("wallpaper_failed")
        except TimeoutError:
            logger.warning("Wallpaper not built: gave up after %.0f seconds", BUILD_DEADLINE_SECONDS)
            return back_to_settings("wallpaper_failed")
        await asyncio.to_thread(save_wallpaper, steamid, data)
        if not await run_db(crud.set_use_wallpaper, db, steamid, True):
            # The account was deleted while the picture was being made: its file must not outlive it (nothing else would ever remove it).
            await asyncio.to_thread(wallpaper_path(steamid).unlink, missing_ok=True)
    finally:
        _building.discard(steamid)
    return back_to_settings()
