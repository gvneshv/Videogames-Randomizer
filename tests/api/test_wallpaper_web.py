"""The wallpaper on the website (routers/wallpaper.py, the Wallpaper card in templates/settings.html).

The real builder (engine + cover downloads) has its own tests in tests/unit/test_wallpaper.py; here it is replaced by a fake, so no test touches the network.
"""

import asyncio
import os
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.db import crud
from app.db.models import User
from app.db.session import Base, get_db
from app.main import app
from app.routers import wallpaper as wallpaper_routes
from app.steam.client import Game as SteamGame
from app.wallpaper.job import NoCoversError
from app.wallpaper.storage import COOLDOWN, save_wallpaper, wallpaper_path, wallpaper_version

BROWSER = {"accept": "text/html"}
ME, OTHER = "76561198000000001", "76561198000000002"
FORM = {"content-type": "application/x-www-form-urlencoded"}


@pytest.fixture
def db(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    monkeypatch.setattr(settings, "media_dir", str(tmp_path / "media"))
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app, follow_redirects=False)
    app.dependency_overrides.clear()


@pytest.fixture
def builds(monkeypatch):
    """Replace the builder; the list records every call as (appids, width, height)."""
    calls: list[tuple[list[int], int, int]] = []

    async def fake(appids, width, height, seed):
        calls.append((list(appids), width, height))
        return b"NEW-JPEG"

    monkeypatch.setattr(wallpaper_routes, "build_wallpaper", fake)
    return calls


def member(db, steamid, games=(10, 20)):
    crud.get_or_create_user(db, steamid)
    if games:
        crud.upsert_owned_games(db, steamid, [SteamGame(appid=a, name=f"G{a}") for a in games])


def aged(steamid, hours):
    """Make the person's wallpaper file look `hours` old (what the one-a-day rule reads)."""
    then = time.time() - hours * 3600
    os.utime(wallpaper_path(steamid), (then, then))


def uses(db, steamid) -> bool:
    db.expire_all()
    user = db.get(User, steamid)
    assert user is not None
    return user.use_wallpaper


def create(client, body="width=2560&height=1440"):
    return client.post("/settings/wallpaper", content=body, headers=FORM)


# --- creating ------------------------------------------------------------------------------------------------------------------------


def test_creating_builds_from_the_owned_games_always_at_4k_stores_it_and_switches_it_on(db, client, login_as, builds):
    member(db, ME, games=(10, 20))
    login_as(client, ME)

    response = create(client)

    assert response.status_code == 303 and response.headers["location"] == "/settings"
    assert sorted(builds[0][0]) == [10, 20] and builds[0][1:] == (3840, 2160)
    assert wallpaper_path(ME).read_bytes() == b"NEW-JPEG"
    assert uses(db, ME) is True


@pytest.mark.parametrize("body", ["", "width=2560&height=1440", "width=abc&height=1080", "width=99999&height=99999", "garbage"])
def test_the_size_is_4k_whatever_the_form_says(db, client, login_as, builds, body):
    member(db, ME)
    login_as(client, ME)

    create(client, body)

    assert builds[0][1:] == (3840, 2160)


def test_an_anonymous_visitor_is_sent_to_the_main_page_and_nothing_is_built(client, builds):
    response = create(client)

    assert response.status_code == 303 and response.headers["location"] == "/" and builds == []


def test_with_no_games_nothing_is_built(db, client, login_as, builds):
    member(db, ME, games=())
    login_as(client, ME)

    response = create(client)

    assert response.headers["location"] == "/settings?notice=wallpaper_no_games" and builds == []
    assert wallpaper_version(ME) is None and uses(db, ME) is False


@pytest.mark.parametrize("error", [NoCoversError("none"), TimeoutError()])
def test_a_failed_build_keeps_the_old_wallpaper_and_the_choice(db, client, login_as, monkeypatch, error):
    member(db, ME)
    save_wallpaper(ME, b"OLD")
    aged(ME, 48)  # old enough that a new one is allowed: the build is what fails here
    login_as(client, ME)

    async def failing(appids, width, height, seed):
        raise error

    monkeypatch.setattr(wallpaper_routes, "build_wallpaper", failing)
    response = create(client)

    assert response.headers["location"] == "/settings?notice=wallpaper_failed"
    assert wallpaper_path(ME).read_bytes() == b"OLD" and uses(db, ME) is False


def test_a_build_that_takes_too_long_is_given_up_on(db, client, login_as, monkeypatch):
    member(db, ME)
    login_as(client, ME)

    async def slow(appids, width, height, seed):
        await asyncio.sleep(5)
        return b"LATE"

    monkeypatch.setattr(wallpaper_routes, "build_wallpaper", slow)
    monkeypatch.setattr(wallpaper_routes, "BUILD_DEADLINE_SECONDS", 0.05)

    assert create(client).headers["location"] == "/settings?notice=wallpaper_failed"
    assert wallpaper_version(ME) is None


def test_a_second_build_for_the_same_person_is_refused_and_the_guard_is_released_afterwards(db, client, login_as, builds):
    member(db, ME)
    login_as(client, ME)

    wallpaper_routes._building.add(ME)
    try:
        assert create(client).headers["location"] == "/settings?notice=wallpaper_busy" and builds == []
    finally:
        wallpaper_routes._building.discard(ME)

    assert create(client).headers["location"] == "/settings" and len(builds) == 1
    assert ME not in wallpaper_routes._building


def test_the_guard_is_released_after_a_failure_too(db, client, login_as, monkeypatch):
    member(db, ME)
    login_as(client, ME)

    async def failing(appids, width, height, seed):
        raise NoCoversError("none")

    monkeypatch.setattr(wallpaper_routes, "build_wallpaper", failing)
    create(client)

    assert ME not in wallpaper_routes._building


def test_a_file_made_for_an_account_deleted_meanwhile_is_removed_again(db, client, login_as, monkeypatch):
    member(db, ME)
    login_as(client, ME)

    async def build_and_lose_the_account(appids, width, height, seed):
        crud.delete_user(db, ME)
        return b"NEW-JPEG"

    monkeypatch.setattr(wallpaper_routes, "build_wallpaper", build_and_lose_the_account)
    create(client)

    assert wallpaper_version(ME) is None


# --- the stylesheet, the picture, the download ---------------------------------------------------------------------------------------


def test_the_stylesheet_is_empty_for_everyone_who_has_no_wallpaper_in_use(db, client, login_as):
    member(db, ME)
    assert ":root" not in client.get("/wallpaper.css").text  # signed out

    login_as(client, ME)
    assert ":root" not in client.get("/wallpaper.css").text  # signed in, nothing made

    save_wallpaper(ME, b"X")
    assert ":root" not in client.get("/wallpaper.css").text  # made, but the default is on


def test_the_stylesheet_points_at_the_versioned_picture_while_it_is_in_use_and_is_never_shared(db, client, login_as):
    member(db, ME)
    save_wallpaper(ME, b"X")
    crud.set_use_wallpaper(db, ME, True)
    login_as(client, ME)

    response = client.get("/wallpaper.css")

    assert f'--bg-image: url("/wallpaper.jpg?v={wallpaper_version(ME)}")' in response.text
    # The header text must stay readable over the picture whatever the theme: it switches to the light values kept in themes.css.
    for name in ("text", "muted", "accent", "shadow", "ring", "brush"):
        assert f"--on-bg-{name}: var(--on-image-{name});" in response.text
    # The stroke shapes are only linked for wallpaper users, so everyone else never downloads them.
    assert '--on-bg-brush-title: url("/static/img/brush-title.png");' in response.text
    assert '--on-bg-brush-toggle: url("/static/img/brush-toggle.png");' in response.text
    assert response.headers["content-type"].startswith("text/css")
    assert response.headers["cache-control"] == "private, no-cache" and response.headers["vary"] == "Cookie"


def test_a_missing_file_is_not_styled_even_if_the_switch_says_on(db, client, login_as):
    member(db, ME)
    crud.set_use_wallpaper(db, ME, True)
    login_as(client, ME)

    assert ":root" not in client.get("/wallpaper.css").text


def test_every_page_links_the_stylesheet_after_the_main_one():
    from pathlib import Path

    base = (Path(__file__).resolve().parents[2] / "app" / "templates" / "base.html").read_text(encoding="utf-8")
    assert base.index("/static/css/app.css") < base.index('href="/wallpaper.css"')


def test_the_picture_is_served_to_its_owner_only(db, client, login_as):
    member(db, ME)
    member(db, OTHER)
    save_wallpaper(ME, b"MINE")
    assert client.get("/wallpaper.jpg").status_code == 404  # signed out

    login_as(client, OTHER)
    assert client.get("/wallpaper.jpg").status_code == 404  # someone else has none

    client.cookies.clear()  # a second login_as would leave both cookies in the jar
    login_as(client, ME)
    response = client.get("/wallpaper.jpg")
    assert response.status_code == 200 and response.content == b"MINE" and response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"] == "private, max-age=31536000, immutable"


def test_the_download_is_an_attachment_that_is_never_cached(db, client, login_as):
    member(db, ME)
    save_wallpaper(ME, b"MINE")
    login_as(client, ME)

    response = client.get("/settings/wallpaper/download")

    assert response.status_code == 200 and response.content == b"MINE"
    assert "attachment" in response.headers["content-disposition"] and wallpaper_routes.DOWNLOAD_NAME in response.headers["content-disposition"]
    assert response.headers["cache-control"] == "private, no-store"


def test_the_download_redirects_when_there_is_nothing_to_download(db, client, login_as):
    assert client.get("/settings/wallpaper/download").headers["location"] == "/"
    member(db, ME)
    login_as(client, ME)
    assert client.get("/settings/wallpaper/download").headers["location"] == "/settings"


# --- the switch ----------------------------------------------------------------------------------------------------------------------


def test_the_switch_goes_both_ways_and_keeps_the_file(db, client, login_as):
    member(db, ME)
    save_wallpaper(ME, b"X")
    login_as(client, ME)

    assert client.post("/settings/wallpaper/use", content="use=1", headers=FORM).headers["location"] == "/settings"
    assert uses(db, ME) is True
    client.post("/settings/wallpaper/use", content="use=0", headers=FORM)
    assert uses(db, ME) is False and wallpaper_version(ME) is not None


def test_the_wallpaper_cannot_be_switched_on_without_one_and_junk_changes_nothing(db, client, login_as):
    member(db, ME)
    login_as(client, ME)

    client.post("/settings/wallpaper/use", content="use=1", headers=FORM)
    assert uses(db, ME) is False

    save_wallpaper(ME, b"X")
    crud.set_use_wallpaper(db, ME, True)
    for junk in ("", "use=maybe", "other=0"):
        client.post("/settings/wallpaper/use", content=junk, headers=FORM)
    assert uses(db, ME) is True


def test_the_switch_needs_a_sign_in(client):
    assert client.post("/settings/wallpaper/use", content="use=1", headers=FORM).headers["location"] == "/"


def test_the_switch_changes_only_the_callers_row(db, client, login_as):
    member(db, ME)
    member(db, OTHER)
    save_wallpaper(ME, b"X")
    login_as(client, ME)

    client.post("/settings/wallpaper/use", content="use=1", headers=FORM)

    assert uses(db, ME) is True and uses(db, OTHER) is False


def test_set_use_wallpaper_never_creates_a_user(db):
    assert crud.set_use_wallpaper(db, "123", True) is False
    assert db.get(User, "123") is None


# --- the settings page ---------------------------------------------------------------------------------------------------------------


def test_the_card_offers_creating_only_when_there_is_no_wallpaper(db, client, login_as):
    member(db, ME)
    login_as(client, ME)

    html = client.get("/settings", headers=BROWSER).text

    assert 'action="/settings/wallpaper"' in html and "Create my wallpaper" in html
    assert "/settings/wallpaper/download" not in html and "/settings/wallpaper/use" not in html and "wallpaper-preview" not in html


def test_the_card_shows_the_switch_and_the_download_but_no_preview_once_there_is_a_wallpaper(db, client, login_as):
    member(db, ME)
    save_wallpaper(ME, b"X")
    aged(ME, 48)
    login_as(client, ME)

    html = client.get("/settings", headers=BROWSER).text
    assert "<img" not in html.split('id="settings-wallpaper"')[1].split("</section>")[0] and "wallpaper-preview" not in html
    assert "Create a new one" in html and "/settings/wallpaper/download" in html
    assert "the default background</strong>" in html and 'name="use" value="1"' in html and "Use my wallpaper" in html

    crud.set_use_wallpaper(db, ME, True)
    html = client.get("/settings", headers=BROWSER).text
    assert "your wallpaper</strong>" in html and 'name="use" value="0"' in html and "Use default background" in html


def test_the_card_has_no_terms_note_any_more_the_sign_in_checkbox_covers_it(db, client, login_as):
    member(db, ME)
    login_as(client, ME)

    assert "Covers come from Steam" not in client.get("/settings", headers=BROWSER).text


# --- one a day ------------------------------------------------------------------------------------------------------------------------


def test_a_second_wallpaper_within_a_day_is_refused_and_changes_nothing(db, client, login_as, builds):
    member(db, ME)
    login_as(client, ME)
    create(client)
    first = wallpaper_version(ME)

    response = create(client)

    assert response.headers["location"] == "/settings?notice=wallpaper_cooldown"
    assert len(builds) == 1 and wallpaper_version(ME) == first


def test_after_a_day_a_new_one_is_allowed_and_replaces_the_old(db, client, login_as, builds):
    member(db, ME)
    login_as(client, ME)
    create(client)
    aged(ME, 24.1)

    assert create(client).headers["location"] == "/settings"
    assert len(builds) == 2 and wallpaper_version(ME) is not None


def test_the_wait_is_per_person_not_per_address(db, client, login_as, builds):
    member(db, ME)
    member(db, OTHER)
    login_as(client, ME)
    create(client)

    client.cookies.clear()
    login_as(client, OTHER)

    assert create(client).headers["location"] == "/settings" and len(builds) == 2


def test_a_failed_try_does_not_start_the_wait(db, client, login_as, monkeypatch):
    member(db, ME)
    login_as(client, ME)
    attempts = []

    async def fails_once(appids, width, height, seed):
        attempts.append(1)
        if len(attempts) == 1:
            raise NoCoversError("none")
        return b"OK"

    monkeypatch.setattr(wallpaper_routes, "build_wallpaper", fails_once)

    assert create(client).headers["location"] == "/settings?notice=wallpaper_failed"
    assert create(client).headers["location"] == "/settings"  # nothing was made, so nothing to wait for
    assert wallpaper_path(ME).read_bytes() == b"OK"


def test_the_card_offers_no_button_while_waiting_and_says_for_how_long(db, client, login_as):
    member(db, ME)
    save_wallpaper(ME, b"X")
    aged(ME, 20.5)
    login_as(client, ME)

    html = client.get("/settings", headers=BROWSER).text

    assert 'action="/settings/wallpaper"' not in html and "Create a new one" not in html
    assert "try again in about 4 hours" in html


def test_the_last_hour_is_said_in_the_singular(db, client, login_as):
    member(db, ME)
    save_wallpaper(ME, b"X")
    aged(ME, 23.9)
    login_as(client, ME)

    assert "in about 1 hour." in client.get("/settings", headers=BROWSER).text


def test_cooldown_is_a_day():
    assert COOLDOWN.total_seconds() == 24 * 3600


def test_the_rights_note_sits_next_to_the_button(db, client, login_as):
    member(db, ME)
    login_as(client, ME)

    html = client.get("/settings", headers=BROWSER).text

    note = "The image is generated for personal, non-commercial use. All rights to the covers belong to their respective rights holders."
    assert note in html and html.index(note) < html.index("Create my wallpaper")


@pytest.mark.parametrize(
    ("notice", "dialog"),
    [
        ("wallpaper_failed", "wallpaper-failed-dialog"),
        ("wallpaper_busy", "wallpaper-busy-dialog"),
        ("wallpaper_no_games", "wallpaper-no-games-dialog"),
        ("wallpaper_cooldown", "wallpaper-cooldown-dialog"),
    ],
)
def test_each_notice_opens_its_own_message(db, client, login_as, notice, dialog):
    member(db, ME)
    login_as(client, ME)

    assert f'id="{dialog}"' in client.get(f"/settings?notice={notice}", headers=BROWSER).text
    assert 'id="wallpaper-' not in client.get("/settings?notice=nonsense", headers=BROWSER).text