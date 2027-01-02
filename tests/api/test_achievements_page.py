"""What the page and its stylesheets must hold for the achievements to work: the markup the script reads, the strings, the tokens and the pictures."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.achievements import catalogue
from app.db import crud
from app.db.session import Base, get_db
from app.main import app

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "app" / "static"
ME = "76561198000000001"
BROWSER = {"accept": "text/html"}


def _collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text)


SCRIPT = _collapse((STATIC / "js" / "achievements.js").read_text(encoding="utf-8"))
KONAMI = _collapse((STATIC / "js" / "konami.js").read_text(encoding="utf-8"))
CSS = (STATIC / "css" / "achievements.css").read_text(encoding="utf-8")
THEMES = (STATIC / "css" / "themes.css").read_text(encoding="utf-8")
DESIGN = (ROOT / "docs" / "DESIGN.md").read_text(encoding="utf-8")


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def pages(db, login_as):
    crud.get_or_create_user(db, ME)
    app.dependency_overrides[get_db] = lambda: db
    signed_in = TestClient(app, follow_redirects=False)
    login_as(signed_in, ME)
    yield signed_in, TestClient(app, follow_redirects=False)
    app.dependency_overrides.clear()


def test_a_signed_in_page_has_the_strip_the_dialog_and_the_script_and_a_signed_out_one_has_none(pages):
    signed_in, anonymous = pages
    html = signed_in.get("/", headers=BROWSER).text
    for needle in ('id="achievements"', 'id="achievement-grid"', 'id="achievement-dialog"', "/static/css/achievements.css", "/static/js/achievements.js"):
        assert needle in html, needle
    assert re.search(r'<section[^>]*id="achievements"[^>]*\bhidden\b', html), "the strip starts hidden: nothing earned, nothing shown"
    landing = anonymous.get("/", headers=BROWSER).text
    assert "achievement" not in landing.lower()


def test_every_string_the_script_reads_is_a_data_attribute_on_the_strip(pages):
    html = pages[0].get("/", headers=BROWSER).text
    found = re.search(r'<section[^>]*id="achievements"[^>]*>', html, re.S)
    assert found
    strip = found.group(0)
    read = set(re.findall(r"text\.(\w+)", SCRIPT))
    assert read == {"step", "top", "next", "toastTitle", "toastMany", "toastManyTitle", "unlocked"}
    for name in read:
        attribute = "data-" + re.sub(r"([A-Z])", lambda m: "-" + m.group(1).lower(), name)
        assert attribute + "=" in strip, attribute
    for placeholder in ("{n}", "{total}", "{next}", "{unit}", "{current}", "{date}"):
        assert placeholder in strip, placeholder


def test_every_id_the_script_looks_up_is_in_the_page(pages):
    html = pages[0].get("/", headers=BROWSER).text
    ids = set(re.findall(r'getElementById\("([\w-]+)"\)', SCRIPT))
    assert ids >= {"achievements", "achievement-grid", "achievement-dialog", "toast", "achievement-dialog-close", "achievement-dialog-earlier", "achievement-dialog-later", "achievement-dialog-date"}
    for name in ids:
        assert f'id="{name}"' in html, name


def test_the_script_does_not_count_its_own_calls_or_the_content_flag_lookups():
    assert 'url.pathname.indexOf("/achievements") === 0' in SCRIPT
    assert "/content-flags$/" in SCRIPT
    assert 'method !== "GET"' in SCRIPT and "url.origin === location.origin" in SCRIPT
    assert "if (response && response.ok) { loadSoon(); }" in SCRIPT, "a failed write changes nothing, so it must not trigger a read"


def test_the_dialog_shows_the_step_as_stored_and_hides_the_bar_when_there_is_no_progress():
    assert "fill(text.step, { n: item.tier, total: item.tiers })" in SCRIPT
    assert "next.hidden = bar.hidden = !progress;" in SCRIPT
    assert "Math.round((progress.current / progress.next_at) * 100)" in SCRIPT


def test_badges_that_arrive_together_make_one_toast_with_a_header_and_a_separate_description():
    assert "queue.push(batch);" in SCRIPT and "batch.length === 1" in SCRIPT
    assert "batch.length > 1 ? TOAST_MANY_MS : TOAST_MS" in SCRIPT, "a list stays longer than one sentence"
    assert 'name.className = "toast-name"' in SCRIPT and 'body.className = "toast-text"' in SCRIPT
    assert 'name.className = "toast-name"' in KONAMI and 'text.className = "toast-text"' in KONAMI
    app_css = (STATIC / "css" / "app.css").read_text(encoding="utf-8").replace("\r\n", "\n")
    assert ".toast-name {\n    display: block;" in app_css and "border-bottom: 1px solid var(--color-accent);" in app_css
    assert "flex-direction: column;" in app_css.split(".toast {")[1].split("}")[0]


def test_the_dialog_pages_through_reached_steps_only_and_shows_when_each_was_reached():
    assert "position = item.history.length - 1;" in SCRIPT, "it opens on the current step"
    assert "target >= 0 && target < shown.history.length" in SCRIPT, "never past what was reached"
    assert 'setArrow("achievement-dialog-earlier", position > 0);' in SCRIPT
    assert 'setArrow("achievement-dialog-later", !latest);' in SCRIPT
    assert "var progress = latest ? item.progress : null;" in SCRIPT, "the bar belongs to the current step only"
    assert "fill(text.unlocked, {" in SCRIPT and "new Date(entry.earned_at)" in SCRIPT
    assert "disabled { visibility: hidden; }" in CSS


def test_the_script_marks_notices_seen_when_it_queues_them_and_claims_a_pending_konami():
    assert 'post("/achievements/seen", {' in SCRIPT and "keys: batch.map(function (item) { return item.key; })" in SCRIPT
    assert 'var PENDING_KEY = "konamiPending"' in SCRIPT and 'var PENDING_KEY = "konamiPending"' in KONAMI
    assert "window.Achievements = { claimKonami: claimKonami }" in SCRIPT


def test_the_secret_theme_still_unlocks_for_everyone_and_the_toast_does_not_use_the_odometer_badge():
    assert 'window.AppTheme.unlock("neon")' in KONAMI
    assert "window.Achievements.claimKonami(" in KONAMI
    assert 'title.className = "toast-title"' in KONAMI and 'title.className = "toast-title"' in SCRIPT
    assert ".toast-title" in (STATIC / "css" / "app.css").read_text(encoding="utf-8")


def test_the_stylesheet_holds_no_colour_of_its_own_and_every_level_has_a_rule():
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgb\(|hsl\(", CSS)
    for level in range(1, catalogue.LEVELS + 1):
        assert f'.achievement[data-level="{level}"]' in CSS and f'.achievement-bar[data-level="{level}"]' in CSS


def test_every_theme_defines_all_nine_tier_colours_and_the_design_doc_lists_them():
    blocks = re.findall(r"(\[data-theme=\"\w+\"\]|:root,\n\[data-theme=\"midnight\"\]) \{(.*?)\n\}", THEMES, re.S)
    assert len(blocks) == 3
    for _, body in blocks:
        for level in range(1, catalogue.LEVELS + 1):
            assert re.search(rf"--tier-{level}: #[0-9A-F]{{6}};", body), level
    for level in range(1, catalogue.LEVELS + 1):
        row = re.search(rf"\| `--tier-{level}` \(\w+\) \| `(#\w+)` \| `(#\w+)` \| `(#\w+)` \|", DESIGN)
        assert row, level
        for theme_block, value in zip(("midnight", "console", "neon"), row.groups()):
            block = re.search(rf'\[data-theme="{theme_block}"\][^{{]*\{{(.*?)\n\}}', THEMES, re.S)
            assert block
            assert f"--tier-{level}: {value};" in block.group(1), (theme_block, level)


def test_the_toast_sits_in_the_bottom_right_corner_on_a_wide_screen_and_centered_on_a_phone():
    """Centered at the bottom it lay over the footer's text and was easy to miss."""
    app_css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")

    assert "left: 50%;" in app_css.split(".toast {")[1].split("}")[0]
    assert "@media (min-width: 52.01rem) {\n    .toast { left: auto; right: 1rem; bottom: 1rem; transform: none; }" in app_css

