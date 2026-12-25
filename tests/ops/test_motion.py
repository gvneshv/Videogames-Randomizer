"""The page's animations (static/js/motion.js, the tick boxes in library.css, the two word lists).

What they look like is checked in a real browser and tried in docs/animation-preview.html; pinned here is what must not drift unseen:
the script's place on the page, the rules it keeps (no colours of its own, nothing that travels with less motion asked for), what its callers do when it is missing,
and the word lists, whose rules (capitals, no digits or signs) exist because the font draws the letters as empty outlines.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "app" / "static"
MOTION = (STATIC / "js" / "motion.js").read_text(encoding="utf-8")
INDEX = (ROOT / "app" / "templates" / "index.html").read_text(encoding="utf-8")
LIBRARY_JS = (STATIC / "js" / "library.js").read_text(encoding="utf-8")
WISHLIST_JS = (STATIC / "js" / "wishlist.js").read_text(encoding="utf-8")
FOLDERS_JS = (STATIC / "js" / "folders.js").read_text(encoding="utf-8")
GAME_CARD_JS = (STATIC / "js" / "game-card.js").read_text(encoding="utf-8")
LIBRARY_CSS = (STATIC / "css" / "library.css").read_text(encoding="utf-8")
FONTS_CSS = (STATIC / "css" / "fonts.css").read_text(encoding="utf-8")


def squash(source: str) -> str:
    return re.sub(r",(?=[\]\)}])", "", "".join(source.split()))


def has_in(source: str, *pieces: str) -> bool:
    return all(squash(piece) in squash(source) for piece in pieces)


def test_the_script_is_loaded_before_the_scripts_that_use_it():
    tag = re.search(r'<script src="/static/js/motion.js" defer ([^>]*)></script>', INDEX)
    assert tag is not None
    for name in ("wishlist", "library", "folders"):
        assert INDEX.index("/static/js/motion.js") < INDEX.index(f"/static/js/{name}.js"), name  # deferred scripts run in page order
    assert 'data-words-path="/static/words/{lang}/{kind}.txt"' in tag.group(1)
    assert 'data-words-default-lang="en"' in tag.group(1)
    for kind in ("completed", "bought"):
        assert re.search(rf'data-fallback-{kind}="[A-Z]+"', tag.group(1))  # what a row shows if no file can be read
        assert (STATIC / "words" / "en" / f"{kind}.txt").is_file()  # the default language must always have its files


ALPHABETS = {"en": "A-Z", "uk": "А-ЯІЇЄҐ"}


def test_the_word_lists_are_per_language_and_hold_only_capitals_and_spaces():
    """The letters are drawn as empty outlines in the display face (latin and cyrillic): a digit or a sign would look out of place or fall back to another face.

    One folder per UI language (`words/<lang>/<kind>.txt`), the language being what <html lang> says; a new language adds a folder and a line in ALPHABETS."""
    folders = sorted(path.name for path in (STATIC / "words").iterdir())
    assert folders == sorted(ALPHABETS), "a language folder without an alphabet here (or the reverse)"
    for lang, letters in ALPHABETS.items():
        for kind in ("completed", "bought"):
            lines = (STATIC / "words" / lang / f"{kind}.txt").read_text(encoding="utf-8").splitlines()
            words = [line.strip() for line in lines if line.strip() and not line.startswith("#")]
            assert len(words) >= 5, f"{lang}/{kind}"  # a short list repeats too soon
            bad = [word for word in words if not re.fullmatch(rf"[{letters}]+(?: [{letters}]+)*", word)]
            assert not bad, f"{lang}/{kind}: not capitals and single spaces only: {bad}"
            # A word narrower than the row is spaced out to it (js/motion.js, SPACING_MAX_EM), so 6 letters is enough; fewer look lost on a wide row.
            short = [word for word in words if len(word) < 6]
            assert not short, f"{lang}/{kind}: too short for a row: {short}"


def test_the_script_picks_the_words_by_the_page_language_with_the_default_as_fallback():
    assert has_in(MOTION, 'data.wordsPath', 'toLowerCase().split("-")[0]', 'data.wordsDefaultLang')
    assert not (STATIC / "words" / "completed.txt").exists() and not (STATIC / "words" / "bought.txt").exists()


def test_the_word_font_is_self_hosted_for_latin_and_cyrillic_and_its_licence_ships():
    fonts = STATIC / "fonts"
    css = (STATIC / "css" / "library.css").read_text(encoding="utf-8")
    chosen = re.search(r'--word-font: "([^"]+)";', css)
    assert chosen is not None and "font-family: var(--word-font)" in css
    assert has_in(MOTION, 'getPropertyValue("--word-font")', 'document.fonts.load("40px " + wordFont(), word)')  # the script loads the face the stylesheet names
    offered = {"Ruslan Display": "ruslan-display", "Oi": "oi"}
    assert chosen.group(1) in offered
    for family, slug in offered.items():  # both ship, so switching is one line
        for subset in ("latin", "cyrillic"):
            name = f"{slug}-{subset}-400-normal.woff2"
            face = rf'font-family: "{family}";[^}}]*url\("\.\./fonts/{name}"\)'
            assert (fonts / name).is_file() and re.search(face, FONTS_CSS), name
        assert "SIL Open Font License" in (fonts / f"OFL-{slug}.txt").read_text(encoding="utf-8")
    assert "https://" not in FONTS_CSS.split("*/", 1)[1]  # no request to Google Fonts


def test_the_landing_tagline_font_is_one_of_the_three_self_hosted_faces_and_their_licences_ship():
    fonts = STATIC / "fonts"
    landing = (STATIC / "css" / "landing.css").read_text(encoding="utf-8")
    chosen = re.search(r'--tagline-font: "([^"]+)";', landing)
    assert chosen is not None and "font-family: var(--tagline-font)" in landing
    offered = {"Great Vibes": "great-vibes", "Marck Script": "marck-script", "Rampart One": "rampart-one"}
    assert chosen.group(1) in offered
    for family, slug in offered.items():  # all three ship while the choice is open, so switching is one line (and a size)
        for subset in ("latin", "cyrillic"):  # the phrase may be translated into Ukrainian
            name = f"{slug}-{subset}-400-normal.woff2"
            face = rf'font-family: "{family}";[^}}]*url\("\.\./fonts/{name}"\)'
            assert (fonts / name).is_file() and re.search(face, FONTS_CSS), name
        assert "SIL Open Font License" in (fonts / f"OFL-{slug}.txt").read_text(encoding="utf-8")
    assert has_in(landing, "@media (max-width: 480px) { :root { --tagline-size: 1.4rem; } }")  # a smaller size on a phone, or the phrase wraps onto five lines
    assert "font-weight: 700" not in landing.split(".landing-tagline span {", 1)[1].split("}", 1)[0]  # none of them has a bold cut: a bold request would be faked


def test_the_script_keeps_its_rules():
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", MOTION)  # no hex colour: the shapes take the theme's variables
    for token in ("var(--color-accent)", "var(--color-text)", "var(--color-error)"):
        assert token in MOTION, token
    assert 'setAttribute("style"' not in MOTION and "innerHTML" not in MOTION  # the page's Content-Security-Policy; and nothing is parsed as markup
    assert has_in(MOTION, '"(prefers-reduced-motion: reduce)"')
    assert has_in(MOTION, "var SPEED = 3;")  # the preview's "Speed" slider, as chosen
    assert has_in(MOTION, "window.Motion = {", "odometer: odometer,", "completeSequence: completeSequence,", "refuse: refuse")


def test_a_counter_reads_the_same_to_a_screen_reader_and_keeps_its_text_when_motion_is_reduced():
    assert has_in(MOTION, 'visual.setAttribute("aria-hidden", "true");', 'hidden.className = "visually-hidden";')  # the strips of digits are never read out
    assert has_in(MOTION, "if (reduced()) {", "el.textContent = text;")
    assert has_in(MOTION, "shape(state.text) !== shape(text)")  # a text whose digits changed in number (99 to 100) is written at once, not rolled into a wrong shape


def test_with_less_motion_the_sequence_is_still_and_the_refusal_only_turns_red():
    assert has_in(MOTION, "var quick = reduced();")
    assert has_in(MOTION, "if (reduced()) {", "return Promise.resolve();")  # refuse: no tilt
    assert "@media (prefers-reduced-motion: reduce) { .library-list li.fx-refused { outline:" in LIBRARY_CSS  # but the row still shows it was refused
    assert "@media (prefers-reduced-motion: reduce) { .library-list input::after { transition: none; } }" in LIBRARY_CSS


def test_the_callers_work_without_the_script_and_wait_for_the_server_first():
    for source in (LIBRARY_JS, WISHLIST_JS, FOLDERS_JS):
        assert "window.Motion" in source
    assert has_in(LIBRARY_JS, 'if (done && window.Motion) {', 'window.Motion.completeSequence(li, "completed").then(settle);', "} else {", "settle();")
    assert has_in(LIBRARY_JS, "window.Motion.odometer(element, value);", "element.textContent = value;")
    assert has_in(WISHLIST_JS, 'await window.Motion.completeSequence(li, "bought");', "li.remove();")  # the row goes after its sequence, inside the "bought" answer
    assert has_in(WISHLIST_JS, "await window.Motion.refuse(li);", "say(text.titleNotYet")  # the dialog explains after the tilt
    assert has_in(FOLDERS_JS, "window.Motion.odometer(poolCount, padded);", "window.Motion.odometer(gameCount, scope.size);")


def test_the_tick_boxes_are_hand_drawn_masks_in_theme_colours():
    for name in ("check-box.svg", "check-tick.svg"):
        assert (STATIC / "icons" / name).is_file() and f'url("../icons/{name}")' in LIBRARY_CSS, name
    assert re.search(r"\.library-list input::before \{ background: var\(--color-border\);", LIBRARY_CSS)
    assert re.search(r"\.library-list input::after \{ background: var\(--color-accent\);", LIBRARY_CSS)
    assert re.search(r"\.library-list input:checked::after \{ clip-path: inset\(0 0 0 0\);", LIBRARY_CSS)  # written left to right when ticked
    assert ".library-list li.completed input::after { display: none; }" in LIBRARY_CSS  # a completed game's box is drawn empty


def test_the_outlined_letters_are_filled_with_the_pages_own_background_so_they_look_hollow():
    """A plain `fill: none` showed the half-opaque panel behind the row, not the wallpaper (the owner's report)."""
    assert has_in(MOTION, 'outline.setAttribute("fill", "url(#" + id + "p)");', "function hollowFill(svg, id)", 'preserveAspectRatio: "xMidYMid slice"')
    assert has_in(MOTION, "window.getComputedStyle(document.body)")  # the same background body paints, not a colour of its own
    assert "paint-order" not in LIBRARY_CSS  # the fill is painted first and the outline over it, or the fill would eat half of the line


def test_a_word_narrower_than_the_row_is_spaced_out_with_a_capped_gap_on_both_copies_of_the_text():
    """The outline and the knock-out copy must get the same textLength, or the fill would leak between the two."""
    assert has_in(MOTION, "var SPACING_MAX_EM = 0.6;", "(word.length - 1) * size * SPACING_MAX_EM", 'node.setAttribute("textLength", target);', 'node.setAttribute("lengthAdjust", "spacing");')
    assert has_in(MOTION, "[outline, cut].forEach(function (node) {")


def test_a_counter_digit_is_only_as_wide_as_itself():
    """A column as wide as the widest digit left a gap beside every "1"."""
    assert has_in(LIBRARY_CSS, '.odo-d::before { content: attr(data-digit); visibility: hidden; line-height: var(--odo-h); }')
    assert has_in(LIBRARY_CSS, '.odo-strip { display: block; position: absolute;', 'overflow-x: visible; overflow-y: clip;')
    assert has_in(MOTION, 'box.dataset.digit = String(digit);', 'settle(box, to);', 'settle(box, digit);')


def test_the_odometer_cells_are_a_whole_number_of_pixels_and_the_strip_moves_by_cells():
    """A strip moved by a percentage of its 50-cell height could rest between two device pixels, so one digit sat a pixel off its neighbours.
    Every height and every offset is now the same `--odo-h`, rounded to whole pixels where the browser has round()."""
    assert has_in(LIBRARY_CSS, ".odo { --odo-h: 1.4em; white-space: pre; }")
    assert has_in(LIBRARY_CSS, ".odo { --odo-h: round(1.4em, 1px); }")
    assert has_in(LIBRARY_CSS, ".odo-d { display: inline-block; position: relative; height: var(--odo-h);")
    assert has_in(LIBRARY_CSS, ".odo-strip > span { display: block; height: var(--odo-h); line-height: var(--odo-h); }")
    assert "will-change" not in LIBRARY_CSS.split(".odo-strip")[1].split("}")[0]


def test_a_counter_sits_on_the_baseline_of_the_text_around_it():
    """The cell used to be `vertical-align: top`, which put a rolling digit above the baseline of "of 3 game(s)".
    The hidden digit (same line height as the strips) now supplies the baseline."""
    assert has_in(LIBRARY_CSS, "overflow-y: clip; vertical-align: baseline; }")
    assert "vertical-align: top" not in LIBRARY_CSS.split(".odo-d {", 1)[1].split("}", 1)[0]
    app_css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
    badge = " ".join(app_css.split(".badge {", 1)[1].split("}", 1)[0].split())
    assert "font: 1rem/1 var(--font-pixel);" in badge and "vertical-align: baseline;" in badge  # 16px: the pixel font's dots land on whole screen pixels
    assert has_in(LIBRARY_CSS, ".badge .odo { --odo-h: 1.15em; }", ".badge .odo { --odo-h: round(1.15em, 1px); }")


def test_the_label_of_a_row_with_a_picture_is_centred_on_it():
    assert has_in(GAME_CARD_JS, 'infoRow(text.infoAge, "", pegiMark(info.pegi), true);', 'infoRow(text.infoMetacritic, "", criticBox, true);', 'term.className = "gc-info-centred";')
    assert has_in(LIBRARY_CSS, ".gc-info dt.gc-info-centred { align-self: center; }")
    assert 'return "translateY(calc(var(--odo-h) * " + -index + "))";' in MOTION
    assert "%" not in MOTION.split("function at(index)")[1].split("}")[0]


def test_the_card_shows_the_ratings_as_pills_and_links_only_metacritic():
    card = (STATIC / "js" / "game-card.js").read_text(encoding="utf-8")
    css = LIBRARY_CSS

    assert 'pill.rel = "noopener noreferrer";' in card and 'pill.target = "_blank";' in card
    assert 'info.metacritic_url.indexOf("https://www.metacritic.com/") === 0' in card
    assert 'return score >= 75 ? "good" : score >= 50 ? "ok" : "bad";' in card
    flat = " ".join(card.split())  # Prettier wraps long lines; a pin must not depend on where
    # PEGI is a picture of its own five marks (a fallback text badge for anything else), the score says it is the PC one.
    assert 'infoRow(text.infoAge, "", pegiMark(info.pegi), true);' in flat
    assert 'var PEGI_MARKS = ["3", "7", "12", "16", "18"];' in flat and 'picture.src = "/static/icons/icons8/pegi-" + rating + ".png";' in flat
    assert 'return ratingPill(words, "pegi");' in flat and "picture.alt = words;" in flat
    assert 'criticMark.dataset.platform = "pc";' in flat and "criticBox.append(criticMark, criticPill);" in flat
    # infoRow must not wipe a control that already has children (it did: the Metacritic box came out empty).
    assert "if (value) { control.textContent = value; }" in flat
    # The mark is a picture, so a screen reader needs its words (what the score belongs to) on the element itself.
    assert 'criticMark.setAttribute("aria-label", text.infoMetacriticPc);' in flat and 'criticMark.setAttribute("role", "img");' in flat
    assert 'data-info-metacritic-pc="Score of the PC version"' in INDEX
    assert '.gc-platform[data-platform="pc"] { -webkit-mask-image: url("../icons/icons8/pc.png");' in css and ".gc-pegi { display: inline-block;" in css
    assert 'data-metacritic-open="Open the game on Metacritic"' in INDEX
    assert ".gc-rating { display: inline-block;" in css and 'a.gc-rating:hover' in css
    # The rating badge must not share a class with the ProtonDB pill (`li.gc-pill`): that put a second, outer border on the ProtonDB pill.
    assert 'pill.className = "gc-rating";' in card and 'item.className = "gc-pill";' in card
    assert ".gc-pill { display: inline-block;" not in css
    for tone in ("good", "ok", "bad"):
        assert f'.gc-rating[data-tone="{tone}"] {{ color: var(--color-score-{tone}); }}' in css