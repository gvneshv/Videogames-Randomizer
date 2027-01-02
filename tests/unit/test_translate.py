"""The translation files and the lookup (app/i18n)."""

import re
from pathlib import Path
from string import Formatter

import pytest
from markupsafe import Markup

from app.i18n.translate import CATALOGUES, LANGUAGES, pick_language, translate

APP = Path(__file__).resolve().parents[2] / "app"


def _placeholders(text: str) -> set[str]:
    return {name for _, name, _, _ in Formatter().parse(text) if name is not None}


def _keys_used_by_templates() -> set[str]:
    return {key for path in (APP / "templates").glob("*.html") for key in re.findall(r"""\bt\(\s*['"]([\w.]+)['"]""", path.read_text(encoding="utf-8"))}


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_language_has_the_same_keys_and_placeholders_as_english(language):
    english, other = CATALOGUES["en"], CATALOGUES[language]

    assert set(other) == set(english)
    for key, text in other.items():
        assert text.strip() and _placeholders(text) == _placeholders(english[key]), key
        assert "<" not in text and not re.search(r"&\w+;", text), f"{key}: the files hold plain text, not HTML"


def test_the_templates_and_the_files_use_the_same_keys():
    assert _keys_used_by_templates() == set(CATALOGUES["en"])


@pytest.mark.parametrize(
    ("cookie", "header", "expected"),
    [
        (None, None, "en"),
        (None, "uk-UA,uk;q=0.9,en;q=0.8", "uk"),
        (None, "en-US,en;q=0.9,uk;q=0.8", "en"),
        (None, "de-DE,uk;q=0.5", "uk"),
        (None, "de-DE,fr;q=0.5", "en"),
        (None, "en;q=0.3, UK;q=0.7", "uk"),
        (None, "uk;q=0", "en"),
        (None, "uk;q=much", "en"),
        ("en", "uk-UA", "en"),
        ("uk", "en-US", "uk"),
        ("xx", "uk", "uk"),
    ],
)
def test_the_choice_wins_over_the_browser_and_english_is_the_fallback(cookie, header, expected):
    assert pick_language(cookie, header) == expected


def test_values_are_escaped_unless_they_are_already_markup():
    plain = translate("en", "landing.hero_lead", site_name="<b>x</b>")
    link = translate("en", "landing.keep_policy", privacy=Markup('<a href="/privacy">P</a>'))

    assert "&lt;b&gt;x&lt;/b&gt;" in plain and "<b>" not in plain
    assert '<a href="/privacy">P</a>' in link


def test_an_unknown_key_is_an_error():
    with pytest.raises(KeyError):
        translate("en", "no.such.key")
