"""LICENSE and NOTICE (repository root): they exist, say what they must, and keep up with the dependencies and fonts.

A notice that lists last year's dependencies is worse than none, so a red test here means "update NOTICE" (and, for a new licence, read it first).
"""

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _text(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_the_licence_reserves_all_rights_and_names_the_owner():
    text = _text("LICENSE")
    assert "Copyright (c) 2026 gvneshv. All rights reserved." in text
    assert "proprietary" in text.lower()
    assert "NOTICE" in text  # third-party material is pointed to, not swallowed


def test_the_footer_and_the_terms_agree_with_the_licence():
    """The footer says (c) 2026 gvneshv and the terms keep all rights; none of the pages may promise an open licence the LICENSE file denies."""
    for template in ("base.html", "tos.html"):
        page = (ROOT / "app" / "templates" / template).read_text(encoding="utf-8")
        assert "MIT licen" not in page and "open source" not in page.lower() and "open-source" not in page.lower()
    assert "gvneshv" in (ROOT / "app" / "templates" / "base.html").read_text(encoding="utf-8")


def test_the_project_declares_itself_proprietary():
    config = tomllib.loads(_text("pyproject.toml"))
    assert config["tool"]["poetry"]["license"] == "Proprietary"


def test_every_direct_dependency_is_named_in_the_notice():
    config = tomllib.loads(_text("pyproject.toml"))
    notice = _text("NOTICE").lower()
    # The "Direct dependencies" sentence specifically: a name that only turns up further down, in the list of licences, must not count.
    start = notice.index("direct dependencies")
    direct = notice[start : notice.index("test and development tools", start)]
    missing = [name for name in config["tool"]["poetry"]["dependencies"] if name != "python" and name.lower() not in direct]
    assert not missing, f"NOTICE does not list as a direct dependency: {missing} (add them to section 2, after reading their licences)"


def test_every_shipped_font_has_its_licence_text_and_is_named_in_the_notice():
    fonts = ROOT / "app" / "static" / "fonts"
    licences = sorted(fonts.glob("OFL-*.txt"))
    assert licences, "the fonts are licensed under the OFL, whose text must ship with them"
    notice = _text("NOTICE")
    for licence in licences:
        assert f"app/static/fonts/{licence.name}" in notice, f"NOTICE does not point to {licence.name}"
    families = {path.name.split("-")[0] for path in fonts.glob("*.woff2")}  # exo, inter, press
    assert len(licences) >= len(families)


def test_the_notice_carries_the_steam_trademark_statement():
    notice = _text("NOTICE")
    assert "trademarks" in notice and "Valve" in notice and "not affiliated" in notice


def test_the_brush_stroke_images_are_credited_to_their_source():
    """The free licence of the images behind the header asks for a credit to the platform; shipping them without it would break that."""
    notice = _text("NOTICE")
    assert "Brush Stroke PNGs by Vecteezy" in notice and "https://www.vecteezy.com/free-png/brush-stroke" in notice
    for name in ("brush-title.png", "brush-toggle.png"):
        assert (ROOT / "app" / "static" / "img" / name).is_file() and name in notice


def test_the_icons_are_credited_and_their_licence_text_ships_with_them():
    """The site inlines Lucide icons (ISC, partly Feather's MIT), and both licences ask for their notice to stay with copies, so the text ships in the static folder."""
    notice = _text("NOTICE")
    assert "Lucide, https://lucide.dev" in notice and "ISC" in notice and "Feather" in notice
    assert "app/static/icons/LICENSE-lucide.txt" in notice
    assert "zodiac-aquarius" in notice  # the "partly" wave is one of its two lines
    licence = (ROOT / "app" / "static" / "icons" / "LICENSE-lucide.txt").read_text(encoding="utf-8")
    assert "ISC License" in licence and "MIT License" in licence


def test_the_phosphor_penguin_is_credited_and_its_licence_text_ships_with_it():
    """One card icon is Phosphor's (MIT), which asks for its copyright and permission notice to stay with copies."""
    notice = _text("NOTICE")
    assert "Phosphor" in notice and "linux-logo" in notice and "app/static/icons/LICENSE-phosphor.txt" in notice
    licence = (ROOT / "app" / "static" / "icons" / "LICENSE-phosphor.txt").read_text(encoding="utf-8")
    assert "MIT License" in licence and "Phosphor Icons" in licence and "The above copyright notice and this permission notice shall be included" in licence
    assert "linux-logo" in (ROOT / "app" / "templates" / "_icons.html").read_text(encoding="utf-8")

