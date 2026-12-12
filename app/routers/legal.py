"""The two legal pages: Terms of Service (/tos) and Privacy Policy (/privacy).

Plain templates with no data of their own: the text lives in templates/tos.html and templates/privacy.html, where it can be read and reviewed as prose.
They are public (no login needed, because a visitor must be able to read them before signing in) and are linked from the footer of every page.

Keep the privacy policy true: it lists every piece of data the app stores, every cookie and browser-storage key, and the retention periods.
`tests/api/test_legal.py` fails when the database columns, the cookie name or the storage keys change without the policy being looked at again.
"""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.routers.common import templates

router = APIRouter()

# Shown at the top of both pages.
# Change it whenever the text changes in a way a reader would care about (not for a typo), and say what changed in the commit that does it.
LEGAL_UPDATED = "12 December 2026"


@router.get("/tos", response_class=HTMLResponse)
async def terms_of_service(request: Request):
    return templates.TemplateResponse(request, "tos.html", {"updated": LEGAL_UPDATED})


@router.get("/privacy", response_class=HTMLResponse)
async def privacy_policy(request: Request):
    return templates.TemplateResponse(request, "privacy.html", {"updated": LEGAL_UPDATED})
