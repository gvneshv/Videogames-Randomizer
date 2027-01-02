"""Interface translations: one flat JSON file per language, looked up by key.

`en.json` and `uk.json` sit next to this module and are meant to be edited by hand: change the text, never the key.
Both must have the same keys and the same `{placeholders}` (tests/unit/test_translate.py), so a missing translation fails the tests instead of reaching a visitor.
The files hold plain text only. Markup (a link, say) is passed in as a placeholder value by the template, so nobody editing a translation can break the HTML.
The files are read once, at start: restart the server after editing them.
"""

import json
from pathlib import Path

from markupsafe import Markup, escape

#: The languages the interface can be shown in.
#: The code is also the value of <html lang>, which picks the animation word lists.
LANGUAGES = ("en", "uk")
DEFAULT_LANGUAGE = "en"
#: Holds the language a person chose with the header switch (routers/language.py).
#: Never set by merely visiting.
LANGUAGE_COOKIE = "lang"
LANGUAGE_COOKIE_MAX_AGE = 365 * 24 * 60 * 60

CATALOGUES: dict[str, dict[str, str]] = {
    code: json.loads((Path(__file__).resolve().parent / f"{code}.json").read_text(encoding="utf-8")) for code in LANGUAGES
}


def _from_accept_language(header: str) -> str | None:
    """The supported language the browser ranks highest in its Accept-Language header, or None.
    Only the primary part counts ("uk-UA" is "uk"); among equal weights the one listed first wins."""
    best, best_weight = None, 0.0
    for part in header.split(","):
        tag, _, parameters = part.partition(";")
        code = tag.strip().lower().split("-")[0]
        name, _, value = parameters.strip().partition("=")
        try:
            weight = float(value) if name.strip() == "q" else 1.0
        except ValueError:
            continue
        if code in LANGUAGES and weight > best_weight:
            best, best_weight = code, weight
    return best


def pick_language(cookie: str | None, accept_language: str | None) -> str:
    """The person's own choice if there is one, else the browser's preference, else English."""
    if cookie in LANGUAGES:
        return cookie
    return _from_accept_language(accept_language or "") or DEFAULT_LANGUAGE


def translate(language: str, key: str, /, **values: object) -> Markup:
    """The text of `key` with its placeholders filled, safe to put in HTML.

    The text and every plain value are escaped; a value that is already `Markup` (a link built by the template) is kept as it is.
    An unknown key raises: it is a programming mistake, and the tests render every key the templates use.
    """
    return Markup(escape(CATALOGUES[language][key])).format(**values)
