"""The game card's loading screen (falling characters), its Hide button, and the quiet restore of the neon theme.

How they look and behave (the rain, the overlay going away, hiding from a pick) is checked in a real browser, not here.
Pinned here is what a browser check cannot cheaply keep pinned: the markup the script looks for, the tokens in every theme,
that the two copies of the character set stay equal, and the rules in the scripts that would silently rot
(what the screen waits for, when it gives up, who closes the card).
"""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.db import crud
from app.db.session import Base, get_db
from app.main import app
from app.steam.client import Game as SteamGame

ME = "76561198000000001"
BROWSER = {"accept": "text/html,application/xhtml+xml"}
ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "app" / "static"


def _read(*parts: str) -> str:
    return (ROOT.joinpath(*parts)).read_text(encoding="utf-8")


def squash(source: str) -> str:
    """Source without whitespace and trailing commas, so a check does not care how Prettier or an editor wraps the code."""
    return re.sub(r",(?=[\]\)}])", "", "".join(source.split()))


CARD_JS = squash(_read("app", "static", "js", "game-card.js"))
CARD_JS_RAW = _read("app", "static", "js", "game-card.js")
RAIN_JS = _read("app", "static", "js", "matrix-rain.js")
THEME_JS = squash(_read("app", "static", "js", "theme.js"))
ACHIEVEMENTS_JS = squash(_read("app", "static", "js", "achievements.js"))
THEMES = _read("app", "static", "css", "themes.css")
DESIGN = _read("docs", "DESIGN.md")
LIBRARY_CSS = _read("app", "static", "css", "library.css")


def has(*needles: str) -> bool:
    return all(squash(needle) in CARD_JS for needle in needles)


@pytest.fixture
def client(tmp_path, monkeypatch, login_as):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    monkeypatch.setattr(settings, "media_dir", str(tmp_path / "media"))
    crud.get_or_create_user(session, ME)
    crud.upsert_owned_games(session, ME, [SteamGame(appid=10, name="Game 10")])
    app.dependency_overrides[get_db] = lambda: session
    c = TestClient(app)
    login_as(c, ME)
    yield c
    app.dependency_overrides.clear()
    session.close()


def _card(client) -> tuple[str, str]:
    html = client.get("/", headers=BROWSER).text
    return html, html.split('<dialog id="game-card-dialog"', 1)[1].split("</dialog>", 1)[0]


# ---- the markup ------------------------------------------------------------------------------------------------------------------


def test_the_loading_screen_is_the_last_child_of_the_card_and_covers_all_of_it(client):
    html, dialog = _card(client)
    actions = dialog.index('<div class="dialog-actions">')
    screen = dialog.index('id="game-card-loading"')
    assert actions < screen, "after the buttons row, so it is painted over it"
    assert "gc-body" not in dialog, "no inner wrapper that would leave a margin around the screen"
    tag = re.search(r'<div class="gc-loading"[^>]*>', dialog)
    assert tag and 'aria-hidden="true"' in tag.group(0) and re.search(r"\shidden(?=[\s>])", tag.group(0)), "decoration only, and off until a card loads"
    assert '<canvas id="game-card-rain"></canvas>' in dialog
    assert "role=" not in tag.group(0) and "aria-live" not in tag.group(0), "a screen reader is not told about decoration"
    assert dialog.rstrip().endswith("</div>") and dialog.rstrip().rsplit("<div", 1)[1].startswith(' class="gc-loading"')


def test_the_rain_script_comes_before_the_card_script(client):
    html, _ = _card(client)
    assert html.index("/static/js/matrix-rain.js") < html.index("/static/js/game-card.js")
    assert re.search(r'<script src="/static/js/matrix-rain.js" defer></script>', html)


def test_the_hide_button_is_in_the_actions_row_starts_hidden_and_has_its_texts(client):
    _, dialog = _card(client)
    actions = dialog.split('<div class="dialog-actions">', 1)[1]
    tag = re.search(r'<button[^>]*id="game-card-hide"[^>]*>', actions)
    assert tag and re.search(r"\shidden(?=[\s>])", tag.group(0)), "shown only for a game in the library list"
    assert actions.index('id="game-card-hide"') < actions.index('id="game-card-lock"')
    for attribute in ("data-hide=", "data-hide-break-sure=", "data-hide-error="):
        assert attribute in dialog


def test_the_loading_screen_css_covers_the_whole_card_and_has_no_colour_of_its_own():
    rule = re.search(r"\.gc-loading \{([^}]*)\}", LIBRARY_CSS)
    assert rule
    body = rule.group(1)
    assert "position: absolute" in body and "inset: 0" in body and "z-index" in body and "background: var(--matrix-bg)" in body
    assert re.search(r"\.gc-loading\[hidden\] \{ display: none; \}", LIBRARY_CSS), "display must not beat the hidden attribute"


def test_while_loading_the_buttons_are_out_of_sight_and_the_border_light_stands_still():
    assert re.search(r"\.dialog\.game-card\.is-loading \{ animation: none; \}", LIBRARY_CSS)
    assert re.search(r"\.dialog\.game-card\.is-loading \.dialog-actions \{ visibility: hidden; \}", LIBRARY_CSS)
    assert has('dialog.classList.add("is-loading");', 'dialog.classList.remove("is-loading");')


def test_the_card_has_one_fixed_height_so_nothing_resizes_while_it_loads():
    rule = re.search(r"\.dialog\.game-card \{ width:[^}]*\}", LIBRARY_CSS)
    assert rule and re.search(r"[^-]height: min\(", rule.group(0)) and "max-height" not in rule.group(0)


# ---- the colours -----------------------------------------------------------------------------------------------------------------


def test_every_theme_defines_the_rain_tokens_and_the_design_doc_lists_them():
    blocks = re.findall(r"(\[data-theme=\"\w+\"\]|:root,\n\[data-theme=\"midnight\"\]) \{(.*?)\n\}", THEMES, re.S)
    assert len(blocks) == 3
    for token in ("--matrix-bg", "--matrix-glyph", "--matrix-head"):
        row = re.search(rf"\| `{token}` \| `(#\w+)` \| `(#\w+)` \| `(#\w+)` \|", DESIGN)
        assert row, token
        for (_, body), value in zip(blocks, row.groups()):
            assert f"{token}: {value};" in body, (token, value)


# ---- the rain script -------------------------------------------------------------------------------------------------------------


def test_the_rain_uses_the_same_characters_as_the_little_running_row():
    """Two copies of one list, in two files that load separately: this keeps the loader row and the rain from drifting apart."""
    row = re.search(r'var MATRIX_CHARS =\s*"([^"]+)"', CARD_JS_RAW)
    rain = re.search(r'var CHARS =\s*"([^"]+)"', RAIN_JS)
    assert row and rain and row.group(1) == rain.group(1)
    assert len(rain.group(1)) >= 40


def test_the_rain_takes_its_colours_from_the_tokens_and_stays_quiet_for_reduced_motion():
    source = squash(RAIN_JS)
    for token in ("--matrix-bg", "--matrix-glyph", "--matrix-head"):
        assert f'"{token}"' in source
    assert 'matchMedia("(prefers-reduced-motion:reduce)").matches' in source
    code = re.sub(r"/\*.*?\*/", "", RAIN_JS, flags=re.S)  # the header comment names some of these on purpose
    for forbidden in ("fetch(", "XMLHttpRequest", "localStorage", "sessionStorage", "innerHTML", "requestAnimationFrame"):
        assert forbidden not in code, forbidden
    assert "clearInterval" in code and "disconnect()" in code, "stopping must release the timer and the observer"


# ---- the loading gate in the card script -----------------------------------------------------------------------------------------


def test_the_loading_screen_waits_for_the_answer_the_cover_and_the_first_screenshots_only():
    assert has("var GATE_THUMBS = 4;", "var GATE_TIMEOUT_MS = 8000;")
    assert has("if (!mine || gate !== mine || !mine.details || mine.thumbs > 0) { return; }")
    assert has("if (cover.hidden && coverEmpty.hidden) { return; }")
    assert has("waiting.details = true;")
    assert has('image.loading = waited ? "eager" : "lazy";')
    assert has("if (image.src !== url) { image.src = url; } else { finish(); }"), "a screenshot that fails twice must stop being waited for"
    assert has("waited.thumbs -= 1;")


def test_the_loading_screen_cannot_outlast_the_card_or_a_dead_picture():
    assert has("mine.timer = window.setTimeout(function () { if (gate === mine) { stopLoading(); } }, GATE_TIMEOUT_MS);")
    assert has('dialog.addEventListener("close", function () { generation += 1; stopLoading();')
    assert has("startLoading(); loadDetails(appid);"), "only a numeric appid loads details, and so only then is there anything to wait for"


def test_a_failed_answer_still_ends_the_wait_and_the_phobia_field_is_not_waited_for():
    assert has("showNote(failure === 503 ? text.unavailable : text.failed); answered();")
    assert not re.search(r"gate[^;]*creatur", CARD_JS, re.I), "the content-warnings field has its own loader"


# ---- the Hide button -------------------------------------------------------------------------------------------------------------


def test_the_hide_button_presses_the_rows_own_button_and_closes_only_when_the_row_says_it_is_hidden():
    assert has('var rowButton = row.querySelector(".row-hide");')
    assert has("rowButton.click();")
    assert has('document.addEventListener("library:hidden", finished);')
    assert has("if (event.detail && event.detail.appid === appid) { forget(); dialog.close(); if (replacement) { replacement(); } }")
    assert has("var replacement = pickAgain;"), "taken before the card closes: closing clears the pick"


def test_hiding_a_locked_in_game_needs_a_second_press_and_a_silent_failure_is_reported():
    assert has('if (row.classList.contains("locked-in") && !hideSure) { hideSure = true; refreshHide(); return; }')
    assert has("lockMessage(text.hideError);")
    assert has("var HIDE_WAIT_MS = 4000;")
    assert has('hideBtn.hidden = !eligible;') and has('lockRow.closest("#library")')


# ---- the neon theme comes back with the account ------------------------------------------------------------------------------------


def test_the_theme_script_can_hand_a_secret_theme_back_without_switching_to_it():
    grant = re.search(r"function grant\(theme\) \{(.*?)\n  \}", _read("app", "static", "js", "theme.js"), re.S)
    assert grant
    assert "select(" not in grant.group(1), "the person keeps the theme they are using"
    assert "syncControls()" in grant.group(1)
    assert "window.AppTheme={unlock:unlock,select:select,grant:grant};" in THEME_JS


def test_the_achievements_script_hands_neon_back_to_whoever_holds_the_konami_achievement():
    assert squash('if (window.AppTheme && items.some(isKonami)) { window.AppTheme.grant("neon"); }') in ACHIEVEMENTS_JS