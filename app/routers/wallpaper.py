"""A person's own wallpaper: make one, switch between it and the default background, download it.

The pieces that already existed (app/wallpaper/: engine, covers, job, storage) know nothing about requests; this is the web side:

- `POST /settings/wallpaper` builds one for the signed-in person from the games they own, always at 4K (`WALLPAPER_SIZE`), and switches it on.
  Once a day per person (`storage.COOLDOWN`).
  The build runs INSIDE the request (a second or two of rendering plus the cover downloads, normally a few seconds),
  and the browser shows a "creating" message meanwhile (js/wallpaper-form.js).
  That is deliberately simpler than a background job with status polling: nothing is lost if the process restarts, and there is no job state to keep.
  The price is a ceiling: Nginx gives up on a request after 60 seconds (docker/nginx/snippets/proxy.conf),
  so `BUILD_DEADLINE_SECONDS` stops the build before that and the person gets a message instead of a bare 504.
- `POST /settings/wallpaper/use` switches between their wallpaper and the default background; the file stays either way.
- `GET /settings/wallpaper/download` hands the file over as a download.
- `GET /wallpaper.jpg` is the picture itself (the page background), for its owner only.
- `GET /wallpaper.css` is answered on EVERY page (base.html links it) and says which background this visitor has.
  The Content-Security-Policy forbids an inline `style=`, so a per-person background has to arrive as a stylesheet (app/security.py, app/static/css/app.css).
  For a visitor who is signed out, or who uses the default, it is an empty stylesheet.

Every route is the signed-in person's own: the SteamID comes from `current_steamid`, never from the address, so nobody can reach anyone else's file.
"""

import asyncio
import datetime
import logging
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.db import crud
from app.db.session import get_db, run_db
from app.ratelimit import WALLPAPER_LIMIT, limiter
from app.routers.common import CurrentSteamId, form_values
from app.wallpaper.job import NoCoversError, build_wallpaper
from app.wallpaper.storage import cooldown_remaining, save_wallpaper, wallpaper_path, wallpaper_version

logger = logging.getLogger(__name__)
router = APIRouter()

#: The name the downloaded file gets.
DOWNLOAD_NAME = "videogames-randomizer-wallpaper.jpg"

#: Every wallpaper is made at 4K: on a smaller screen the browser scales it down and it still looks better than a native-size one.
#  A size choice for the person may come later; the builder already accepts any size (engine.clamp_size bounds it).
WALLPAPER_SIZE = (3840, 2160)

#: Stop a build after this long. Nginx drops the request at 60 s, so this must stay below that.
BUILD_DEADLINE_SECONDS = 45.0

#: People whose wallpaper is being built right now, so a second press (or a second tab) does not start a second build for the same person.
#  Per worker process, like the other in-memory guards (app/ratelimit.py): it stops the double click, which is its job.
_building: set[str] = set()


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
        # Same selector and specificity as the defaults in app.css and themes.css, and linked after them, so this wins.
        # The header colors move to the fixed light ones (themes.css), because the wallpaper is dark where the title sits, whatever the theme.
        css = (
            ":root {\n"
            f'    --bg-image: url("/wallpaper.jpg?v={version}");\n'
            "    --on-bg-text: var(--on-image-text);\n"
            "    --on-bg-muted: var(--on-image-muted);\n"
            "    --on-bg-accent: var(--on-image-accent);\n"
            "    --on-bg-shadow: var(--on-image-shadow);\n"
            "    --on-bg-ring: var(--on-image-ring);\n"
            "    --on-bg-brush: var(--on-image-brush);\n"
            '    --on-bg-brush-title: url("/static/img/brush-title.png");\n'
            '    --on-bg-brush-toggle: url("/static/img/brush-toggle.png");\n'
            "}\n"
        )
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

    One a day per person: a second try within `storage.COOLDOWN` of the last one is refused with a message and costs nothing.
    A FAILED build does not start the wait (nothing was made), so someone whose build failed may try again; the per-address limit stops that from being abused.

    Failures change nothing: the old wallpaper, if any, stays, and the person lands back on the settings with a message (`?notice=`).
    """
    if steamid is None:
        return RedirectResponse("/", status_code=303)
    if cooldown_remaining(steamid) > datetime.timedelta(0):
        return back_to_settings("wallpaper_cooldown")
    if steamid in _building:
        return back_to_settings("wallpaper_busy")
    _building.add(steamid)
    try:
        appids = await run_db(crud.get_owned_appids, db, steamid)
        if not appids:
            return back_to_settings("wallpaper_no_games")
        try:
            data = await asyncio.wait_for(build_wallpaper(appids, *WALLPAPER_SIZE, secrets.randbits(31)), BUILD_DEADLINE_SECONDS)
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