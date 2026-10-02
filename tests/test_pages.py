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