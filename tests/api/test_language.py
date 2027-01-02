"""The interface language: what a page is shown in, and the header switch (routers/language.py)."""

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.i18n.translate import CATALOGUES
from app.main import app

UK = CATALOGUES["uk"]


@pytest.fixture
def client():
    return TestClient(app)


def test_an_ordinary_visit_is_english_and_sets_no_language_cookie(client):
    response = client.get("/")

    assert '<html lang="en"' in response.text and CATALOGUES["en"]["landing.hero_title"] in response.text
    assert "lang=" not in response.headers.get("set-cookie", "")


def test_a_ukrainian_browser_gets_ukrainian(client):
    html = client.get("/", headers={"accept-language": "uk-UA,uk;q=0.9"}).text

    assert '<html lang="uk"' in html
    for key in ("landing.hero_title", "landing.tagline", "landing.step_1_text", "header.dark_mode", "footer.terms"):
        assert UK[key] in html, key
    assert CATALOGUES["en"]["landing.hero_title"] not in html
    assert f'data-label-neon="{UK["header.neon_mode"]}"' in html


@pytest.mark.parametrize("notice", ["terms_required", "login_failed", "account_deleted"])
def test_the_sign_in_messages_are_translated_with_their_button(client, notice):
    html = client.get(f"/?notice={notice}", headers={"accept-language": "uk"}).text

    assert f'>{UK["common.got_it"]}</button>' in html and "Got it" not in html


def test_the_chosen_language_is_remembered_and_beats_the_browser(client):
    response = client.get("/language/uk", follow_redirects=False)
    cookie = response.headers["set-cookie"].lower()

    assert response.status_code == 303 and response.headers["location"] == "/"
    assert cookie.startswith("lang=uk;") and "httponly" in cookie and "samesite=lax" in cookie and "max-age=31536000" in cookie
    assert '<html lang="uk"' in client.get("/", headers={"accept-language": "en-US"}).text


def test_the_cookie_is_secure_when_the_session_cookie_is(client, monkeypatch):
    monkeypatch.setattr(type(settings), "session_https_only", property(lambda self: True))

    assert "secure" in client.get("/language/en", follow_redirects=False).headers["set-cookie"].lower()


@pytest.mark.parametrize(
    ("referer", "location"),
    [
        ("http://testserver/privacy", "/privacy"),
        ("http://testserver/?notice=login_failed", "/?notice=login_failed"),
        ("https://evil.example/steal", "/steal"),  # the other host is dropped: only a path on this site is ever followed
        ("https://evil.example//evil.example", "/"),
        ("https://evil.example/\\evil.example", "/"),
        ("evil.example", "/"),
        ("", "/"),
    ],
)
def test_the_switch_goes_back_to_a_page_of_this_site_only(client, referer, location):
    response = client.get("/language/uk", headers={"referer": referer}, follow_redirects=False)

    assert response.headers["location"] == location


def test_an_unknown_language_is_not_found_and_sets_nothing(client):
    response = client.get("/language/de", follow_redirects=False)

    assert response.status_code == 404 and "lang=" not in response.headers.get("set-cookie", "")


def test_the_switch_marks_the_language_in_use(client):
    html = client.get("/", headers={"accept-language": "uk"}).text

    assert '<a href="/language/uk" lang="uk" aria-current="true">UA</a>' in html
    assert '<a href="/language/en" lang="en">EN</a>' in html


@pytest.mark.parametrize("path", ["/privacy", "/tos"])
def test_the_legal_pages_stay_english_and_say_so(client, path):
    html = client.get(path, headers={"accept-language": "uk"}).text

    assert '<main class="panel main-panel" lang="en">' in html
    assert UK["footer.privacy"] in html  # the frame around them is translated


def test_the_policy_lists_the_language_cookie(client):
    assert "<code>lang</code>" in client.get("/privacy").text


def test_the_header_controls_wrap_on_a_narrow_phone_instead_of_being_clipped(client):
    """The header hides what overflows it, so a control that does not wrap is silently cut off (seen at 320px with the language switch added)."""
    css = client.get("/static/css/app.css").text

    rule = css.split(".theme-control {", 1)[1].split("}", 1)[0]
    assert "flex-wrap: wrap" in rule and "min-width: 0" in rule
