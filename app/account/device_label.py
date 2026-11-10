"""A short, human label for the browser behind a sign-in ("Firefox on Linux"), made from its User-Agent header.

Only this label is stored (`UserSession.device`), never the header itself: the header is a fairly good fingerprint, the label is not.
It is a hint so a person can recognise their own devices in the settings list.
It is guessed from what the browser claims about itself:
Brave and some privacy-minded browsers pretend to be Chrome or Firefox, and iPads in desktop mode say they are Macs.
The order of the checks matters because browsers include each other's names (Edge says "Chrome" and "Safari" too, Chrome says "Safari"),
so the most specific name is tested first.
"""

import re

UNKNOWN = "Unknown browser"

#: A real header is far below this; cutting first keeps the regular expressions below cheap on a hostile one.
MAX_HEADER_LENGTH = 512

# (label, pattern), most specific first.
_BROWSERS = (
    ("Edge", re.compile(r"\b(Edg|EdgA|EdgiOS|Edge)/")),
    ("Opera", re.compile(r"\b(OPR|OPiOS|Opera)\b")),
    ("Samsung Internet", re.compile(r"\bSamsungBrowser/")),
    ("Firefox", re.compile(r"\b(Firefox|FxiOS)/")),
    ("Chrome", re.compile(r"\b(Chrome|CriOS|Chromium)/")),
    ("Safari", re.compile(r"\bSafari/")),  # Chrome and friends also say Safari, which is why this one is last
)

# Android before Linux (Android's header says "Linux"), iOS before macOS (iPhone's header says "like Mac OS X").
_SYSTEMS = (
    ("Windows", re.compile(r"\bWindows\b")),
    ("Android", re.compile(r"\bAndroid\b")),
    ("iOS", re.compile(r"\b(iPhone|iPad|iPod)\b")),
    ("macOS", re.compile(r"\b(Macintosh|Mac OS X)\b")),
    ("ChromeOS", re.compile(r"\bCrOS\b")),
    ("Linux", re.compile(r"\b(Linux|X11)\b")),
)


def _first_match(table, text: str) -> str | None:
    return next((label for label, pattern in table if pattern.search(text)), None)


def describe_browser(user_agent: str | None) -> str:
    """"Firefox on Linux", "Chrome on Android", "Safari", "Browser on Windows" or "Unknown browser"; never empty, never longer than about 30 characters."""
    text = (user_agent or "")[:MAX_HEADER_LENGTH]
    browser = _first_match(_BROWSERS, text)
    system = _first_match(_SYSTEMS, text)
    if browser and system:
        return f"{browser} on {system}"
    if browser:
        return browser
    if system:
        return f"Browser on {system}"
    return UNKNOWN
