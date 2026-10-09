"""Things more than one router needs: the Jinja environment and the display-name refresh.

Kept out of main.py so routers can import them without importing the app itself (main imports the routers, so the reverse would be a circular import).
"""

from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.db import crud
from app.steam.client import get_persona_name

# Path is relative to the working directory, so run the app from the project root (same rule as the /static mount in main.py).
templates = Jinja2Templates(directory="app/templates")
# Available in every template as {{ site_name }}; see Settings.site_name.
templates.env.globals["site_name"] = settings.site_name


async def refresh_persona_name(db: Session, steamid: str) -> None:
    """Fetch and store the user's current display name.
    Best-effort: if Steam doesn't answer, the old name (or none) stays."""
    name = await get_persona_name(steamid, settings.steam_api_key)
    if name:
        await run_in_threadpool(crud.set_persona_name, db, steamid, name)