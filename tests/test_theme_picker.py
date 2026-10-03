"""Header theme controls: a light/dark switch for everyone, with the secret neon theme absent until js/konami.js adds it."""

from fastapi.testclient import TestClient

from app.main import app


def test_header_has_a_switch_and_a_dropdown_with_only_the_public_themes():
    html = TestClient(app).get("/").text

    assert 'id="theme-toggle"' in html
    # Both labels are in the markup; CSS shows the one matching <html data-theme>, so the label can't go stale.
    assert '<span class="label-dark">Dark mode</span>' in html
    assert '<span class="label-light">Light mode</span>' in html
    assert '<option value="midnight">' in html
    assert '<option value="console">' in html
    assert 'value="neon"' not in html


def test_dropdown_starts_hidden_so_the_switch_is_what_visitors_see():
    html = TestClient(app).get("/").text

    assert '<label id="theme-picker-label" hidden>' in html


def test_themes_css_still_defines_neon_for_when_it_is_unlocked():
    css = TestClient(app).get("/static/css/themes.css").text

    assert '[data-theme="neon"]' in css