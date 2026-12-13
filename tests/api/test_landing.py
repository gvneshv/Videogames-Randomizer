"""The landing page: what `GET /` shows a visitor who is not signed in (templates/landing.html)."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import crud
from app.db.session import Base, get_db
from app.main import app
from app.routers import pages

BROWSER = {"accept": "text/html"}


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def shots(tmp_path, monkeypatch):
    """An empty screenshot folder, so the tests do not depend on which files the owner has added."""
    monkeypatch.setattr(pages, "LANDING_IMAGE_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def member(client, login_as):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    crud.get_or_create_user(session, "steam1")
    app.dependency_overrides[get_db] = lambda: session
    login_as(client, "steam1")
    yield client
    app.dependency_overrides.clear()
    session.close()


def landing(client, address="/") -> str:
    return client.get(address, headers=BROWSER).text


def test_every_login_link_leads_to_the_one_form(client):
    html = landing(client)

    assert html.count('action="/auth/steam/login"') == 1 and html.count('name="accept"') == 1
    assert html.count('href="#login"') == 2  # the header's and the hero's
    assert html.count('id="login"') == 1 and html.index('id="login"') < html.index('name="accept"')


def test_see_how_it_works_points_at_the_features(client):
    html = landing(client)

    assert 'href="#features"' in html and html.count('id="features"') == 1


def test_the_page_scrolls_as_one_document_and_loads_no_app_scripts(client):
    html = landing(client)

    assert 'class="shell landing"' in html and 'class="workspace landing-page"' in html
    assert "/static/css/landing.css" in html
    assert "library.js" not in html and "wishlist.js" not in html and "game-card" not in html
    assert ".shell.landing { height: auto;" in client.get("/static/css/landing.css").text


def test_a_missing_screenshot_leaves_no_image_behind(client, shots):
    assert 'class="feature-shot"' not in landing(client)


def test_each_screenshot_file_shows_up_in_its_own_row(client, shots):
    (shots / "pool.png").write_bytes(b"x")

    html = landing(client)

    assert html.count('class="feature-shot"') == 1
    row = html.split('<article class="feature">')[2]
    assert 'src="/static/landing/pool.png"' in row


def test_the_screenshots_are_looked_for_in_the_folder_that_is_served():
    assert pages.LANDING_IMAGE_DIR.parts[-3:] == ("app", "static", "landing")
    assert pages.LANDING_SHOTS == ("pick", "pool", "wishlist")


@pytest.mark.parametrize(
    ("notice", "dialog_id"),
    [("terms_required", "terms-required-dialog"), ("login_failed", "login-failed-dialog"), ("account_deleted", "account-deleted-dialog")],
)
def test_a_sign_in_message_still_opens_as_a_dialog(client, notice, dialog_id):
    html = landing(client, f"/?notice={notice}")

    assert f'id="{dialog_id}"' in html and "auto-open-dialog.js" in html


def test_an_ordinary_visit_opens_nothing(client):
    assert "data-auto-open" not in landing(client)


def test_a_signed_in_person_gets_the_app_and_not_the_landing_page(member):
    html = landing(member)

    assert "Logged in as" in html and "landing" not in html and 'href="#login"' not in html