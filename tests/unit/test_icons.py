"""The inline icons (templates/_icons.html): every icon a template asks for exists, and none sits there unused."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = ROOT / "app" / "templates"
ICONS = (TEMPLATES / "_icons.html").read_text(encoding="utf-8")


def _defined() -> set[str]:
    return set(re.findall(r'(?:if|elif) name == "([\w-]+)"', ICONS))


def _used() -> set[str]:
    used: set[str] = set()
    for path in TEMPLATES.glob("*.html"):
        if path.name != "_icons.html":
            used |= set(re.findall(r'icon\("([\w-]+)"\)', path.read_text(encoding="utf-8")))
    return used


def test_every_icon_a_template_asks_for_is_defined():
    """An unknown name renders an empty <svg>, so a typo would show nothing and raise nothing."""
    assert _used() - _defined() == set()


def test_no_icon_is_defined_without_being_used():
    assert _defined() - _used() == set()


def test_the_icons_are_decoration_drawn_in_the_text_colour():
    """aria-hidden: the button around an icon carries the name.
    currentColor: the theme colours it, with no per-theme rule."""
    assert 'aria-hidden="true"' in ICONS and 'stroke="currentColor"' in ICONS
    assert "style=" not in ICONS  # the CSP forbids inline styles; the size is in app.css
