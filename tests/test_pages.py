"""Tests for page-level behavior that isn't tied to one feature: the themed 404 page."""

import pytest
from fastapi.testclient import TestClient

from app.main import app

BROWSER = {"accept": "text/html,application/xhtml+xml"}


@pytest.fixture
def client():
    return TestClient(app)


def test_404_page_for_logged_out_visitor(client):
    response = client.get("/no-such-page", headers=BROWSER)

    assert response.status_code == 404
    assert "Page not found" in response.text
    assert "Back to the main page" in response.text
    assert 'href="/"' in response.text


def test_404_page_for_logged_in_user_points_to_the_library(client, login_as):
    login_as(client, "steam1")

    response = client.get("/no-such-page", headers=BROWSER)

    assert response.status_code == 404
    assert "Back to your library" in response.text


def test_404_stays_json_for_non_browser_requests(client):
    response = client.get("/no-such-page", headers={"accept": "application/json"})

    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


def test_missing_static_file_is_not_an_html_page(client):
    response = client.get("/static/fonts/missing.woff2", headers=BROWSER)

    assert response.status_code == 404
    assert "Page not found" not in response.text


def test_every_page_carries_the_site_name_and_the_valve_disclaimer(client):
    html = client.get("/").text

    assert "<title>Videogames Randomizer</title>" in html
    assert "not affiliated with, endorsed by, or sponsored by Valve Corporation" in html
    assert "trademarks and/or registered trademarks of Valve Corporation" in html


def test_background_image_is_switched_on_by_one_attribute_that_css_also_keys_on(client):
    html = client.get("/").text
    app_css = client.get("/static/css/app.css").text
    themes_css = client.get("/static/css/themes.css").text

    assert '<html lang="en" data-theme="midnight" data-bg="image">' in html
    # The image URL and the header's light-on-image colors hang off the same attribute, so they can't get out of step.
    assert ':root[data-bg="image"] { --bg-image: url(' in app_css
    assert ':root[data-bg="image"] {' in themes_css


def test_footer_is_a_panel_and_the_favicon_is_declared(client):
    html = client.get("/").text

    assert '<footer class="panel site-footer">' in html
    assert '<link rel="icon" type="image/png" href="/static/img/shuffle.png">' in html