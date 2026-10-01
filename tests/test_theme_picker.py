"""The secret neon theme must not be offered to ordinary visitors;
it is only added to the picker by js/konami.js after the code is entered."""

from fastapi.testclient import TestClient

from app.main import app


def test_picker_lists_only_the_public_themes():
    html = TestClient(app).get("/").text

    assert '<option value="midnight">' in html
    assert '<option value="console">' in html
    assert 'value="neon"' not in html


def test_themes_css_still_defines_neon_for_when_it_is_unlocked():
    css = TestClient(app).get("/static/css/themes.css").text

    assert '[data-theme="neon"]' in css