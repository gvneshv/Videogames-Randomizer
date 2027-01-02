"""The header's language switch: remember the choice in a cookie and go back where the person was.

A plain link and a redirect, so it works without script.
"""

from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from app.config import settings
from app.i18n.translate import LANGUAGE_COOKIE, LANGUAGE_COOKIE_MAX_AGE, LANGUAGES

router = APIRouter()


def _local_path(referer: str) -> str:
    """The path and query of the page the person came from, as an address on THIS site; "/" when there is none.

    The host of the Referer is dropped, never followed.
    A path that a browser could read as another host ("//x", "/\\x") goes to "/" too.
    """
    parts = urlsplit(referer)
    path = parts.path
    if not path.startswith("/") or path.startswith("//") or "\\" in path:
        return "/"
    return f"{path}?{parts.query}" if parts.query else path


@router.get("/language/{code}")
async def choose_language(code: str, request: Request):
    if code not in LANGUAGES:
        raise HTTPException(status_code=404)
    response = RedirectResponse(_local_path(request.headers.get("referer", "")), status_code=303)
    response.set_cookie(
        LANGUAGE_COOKIE,
        code,
        max_age=LANGUAGE_COOKIE_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=settings.session_https_only,
    )
    return response
