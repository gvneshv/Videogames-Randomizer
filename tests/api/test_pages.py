"""Tests for page-level behavior that isn't tied to one feature: the themed 404 page."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import crud
from app.db.session import Base, get_db
from app.main import app
from app.steam.client import Game as SteamGame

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


def test_the_default_background_is_the_plain_theme_color_and_the_header_text_follows_the_theme(client):
    html = client.get("/").text
    app_css = client.get("/static/css/app.css").text
    themes_css = client.get("/static/css/themes.css").text

    # Nothing turns an image on by default: no attribute on <html>, no default picture in the stylesheet.
    assert '<html lang="en" data-theme="midnight">' in html
    assert "data-bg" not in html and "data-bg" not in app_css and "data-bg" not in themes_css
    assert "bg.png" not in app_css
    assert "--bg-image: none;" in app_css
    # So the header text follows the theme (dark on the light theme) ...
    assert "--on-bg-text: var(--color-text);" in themes_css
    # ... and the light-on-image colors exist only as values for the wallpaper stylesheet to point at.
    assert "--on-image-text: #F0F6FC;" in themes_css
    # The header's ring and edge are off by default too: only a wallpaper (wallpaper.css) switches them on.
    assert "--on-bg-ring: none;" in themes_css and "--on-bg-brush: transparent;" in themes_css and "--on-bg-brush-title: none;" in themes_css


def test_footer_is_a_panel_and_the_favicon_is_declared(client):
    html = client.get("/").text

    assert '<footer class="panel site-footer">' in html
    assert '<link rel="icon" type="image/png" href="/static/img/shuffle.png">' in html


# ---- "pick a game" with nothing to pick from ----------------------------------------------------------------------------------------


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
def db_client(db):
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_picking_with_an_empty_library_opens_the_no_games_dialog(db, db_client, login_as):
    crud.get_or_create_user(db, "steam1")
    login_as(db_client, "steam1")

    html = db_client.post("/randomize").text

    assert '<dialog id="no-games-dialog"' in html
    assert "No games fetched yet" in html
    assert 'data-auto-open open>' in html  # visible even without script; auto-open-dialog.js reopens it as a modal
    assert '<form action="/games/refresh" method="post"><button class="btn btn-primary" type="submit">Fetch my games</button></form>' in html
    assert '<script src="/static/js/auto-open-dialog.js" defer></script>' in html
    assert 'class="error"' not in html  # the old inline red line is gone


def test_the_no_games_dialog_is_not_shown_when_games_exist_but_all_are_unticked(db, db_client, login_as):
    crud.get_or_create_user(db, "steam1")
    crud.upsert_owned_games(db, "steam1", [SteamGame(appid=10, name="Half-Life")])
    crud.set_included(db, "steam1", [10], False)
    login_as(db_client, "steam1")

    html = db_client.post("/randomize").text

    assert "no-games-dialog" not in html
    assert "Every game is unticked" in html  # shown as a dialog (see tests/api/test_alerts.py); the library panel stays on the page behind it


def test_the_no_games_dialog_does_not_appear_on_an_ordinary_visit(db, db_client, login_as):
    crud.get_or_create_user(db, "steam1")
    login_as(db_client, "steam1")

    assert "no-games-dialog" not in db_client.get("/").text
    assert "no-games-dialog" not in db_client.get("/?error=no_games").text  # the page is never driven by a query parameter


def test_the_dialog_script_is_served(db_client):
    response = db_client.get("/static/js/auto-open-dialog.js")

    assert response.status_code == 200
    assert "showModal" in response.text


def test_the_account_id_draws_no_border_on_hover_and_only_the_keyboard_gets_a_solid_ring(client):
    css = client.get("/static/css/app.css").text

    assert "dashed" not in css
    assert ".account-id-value:hover" not in css  # a tap leaves :hover stuck on a phone, so a hover border would stay after copying
    assert ".account-id-value:focus-visible { outline: 2px solid var(--color-accent);" in css


def test_a_long_hidden_game_name_wraps_inside_its_own_room_and_leaves_the_button_at_the_right(client):
    css = client.get("/static/css/app.css").text

    assert ".hidden-name { flex: 1 1 0; min-width: 0;" in css


def test_a_short_screen_scrolls_the_page_instead_of_squeezing_the_library_list_to_nothing(client):
    # The files are served as they are on disk: CRLF on a Windows checkout, LF elsewhere.
    # The rules are compared with one kind of line ending.
    app_css = client.get("/static/css/app.css").text.replace("\r\n", "\n")
    library_css = client.get("/static/css/library.css").text.replace("\r\n", "\n")

    assert "@media (max-height: 34rem) {\n    .shell { height: auto; min-height: 100dvh; }" in app_css
    assert "@media (max-height: 34rem) and (min-width: 52.01rem) {\n    .library-list { flex: 1 1 0px; min-height: 9rem; }" in library_css


def test_the_title_and_the_theme_switch_get_a_brush_stroke_on_small_screens_only(client):
    css = client.get("/static/css/app.css").text.replace("\r\n", "\n")  # CRLF on a Windows checkout
    small = css[css.index("@media (max-width: 52rem), (max-height: 34rem) {\n    /* A stroke wider"):]
    small = small[: small.index("\n}\n")]

    assert ".site-header { overflow-x: clip; }" in small  # a stroke past the right edge must not make the page scroll sideways
    assert ".theme-toggle::before {" in small and "background: var(--on-bg-brush);" in small
    assert ".site-title::before { mask-image: var(--on-bg-brush-title);" in small
    assert ".theme-toggle::before { mask-image: var(--on-bg-brush-toggle);" in small
    assert "mask-size: 100% 100%;" in small  # the strokes are drawn to fit the box, so they are stretched on purpose (preserveAspectRatio="none")
    assert "box-shadow: var(--on-bg-edge)" not in css
    assert "@media (max-width: 26.5rem) {\n    .site-title::before { width: 70%; }\n}" in css  # phone portrait only: the title is on two lines there
    for name in ("brush-title.png", "brush-toggle.png"):
        response = client.get(f"/static/img/{name}")
        assert response.status_code == 200 and response.content[:8] == b"\x89PNG\r\n\x1a\n"
        assert len(response.content) < 100_000  # they are loaded on every page of a wallpaper user: keep them small