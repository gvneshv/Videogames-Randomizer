"""The clear button of the search fields: every field is built by the one macro, and the button's visibility is CSS's, not script's."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INDEX = (ROOT / "app" / "templates" / "index.html").read_text(encoding="utf-8")
CSS = (ROOT / "app" / "static" / "css" / "library.css").read_text(encoding="utf-8")
SCRIPT = (ROOT / "app" / "static" / "js" / "search-clear.js").read_text(encoding="utf-8")


def test_no_search_field_is_written_by_hand():
    """A bare <input type="search"> would have no clear button; the macro is the only place one is written."""
    assert INDEX.count('<input type="search"') == 1
    assert INDEX.index('<input type="search"') > INDEX.index("{% macro search_box(")
    assert INDEX.index('<input type="search"') < INDEX.index("{% endmacro %}", INDEX.index("{% macro search_box("))
    assert re.findall(r'\{\{ search_box\("([\w-]+)"', INDEX) == ["library-search", "wishlist-search", "folder-games-search"]


def test_the_button_follows_the_field_and_has_a_name():
    """The CSS rule that hides it for an empty field needs it to be the field's next sibling; the name is for screen readers."""
    macro = INDEX.split("{% macro search_box(")[1].split("{% endmacro %}")[0]
    assert re.search(r'<input [^>]*class="search"[^>]*>\s*<button type="button" class="search-clear" aria-label="Clear the search"', macro)
    assert 'placeholder="{{ placeholder }}"' in macro  # :placeholder-shown only works while a placeholder exists


def test_the_button_shows_only_while_the_field_has_text_and_the_browsers_own_is_hidden():
    assert re.search(r"\.search:placeholder-shown \+ \.search-clear \{ display: none; \}", CSS)
    assert re.search(r"\.search::-webkit-search-cancel-button \{ -webkit-appearance: none; appearance: none; \}", CSS)


def test_the_click_empties_the_field_and_tells_the_pages_own_search():
    assert 'field.value = "";' in SCRIPT
    assert 'field.dispatchEvent(new Event("input", { bubbles: true }));' in SCRIPT
    assert "field.focus();" in SCRIPT
    assert 'src="/static/js/search-clear.js"' in INDEX


def test_the_cross_is_lucides_x():
    icons = (ROOT / "app" / "templates" / "_icons.html").read_text(encoding="utf-8")
    assert '{%- elif name == "x" -%}\n<path d="M18 6 6 18" /><path d="m6 6 12 12" />' in icons.replace("\r\n", "\n")