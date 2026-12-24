"""The settings page (routers/account_settings.py, templates/settings.html): who can open it, what it offers, and deleting your own account."""

import datetime
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.db import crud
from app.db.models import User, UserGame, UserSession
from app.db.session import Base, get_db
from app.main import app
from app.steam.client import Game as SteamGame
from app.wallpaper.storage import wallpaper_path

BROWSER = {"accept": "text/html"}
ME, OTHER = "76561198000000001", "76561198000000002"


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


def member(db, steamid):
    """An account with a game, an account ID and a wallpaper file."""
    crud.get_or_create_user(db, steamid)
    crud.upsert_owned_games(db, steamid, [SteamGame(appid=10, name="A")])
    crud.ensure_account_id(db, steamid)
    path = wallpaper_path(steamid)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"jpeg")


def exists(db, steamid) -> bool:
    db.expire_all()
    return db.get(User, steamid) is not None


# --- opening the page ------------------------------------------------------------------------------------------------------------------


def test_a_visitor_who_is_not_signed_in_is_sent_to_the_main_page(client):
    response = client.get("/settings", headers=BROWSER)

    assert response.status_code == 303 and response.headers["location"] == "/"


def test_the_page_offers_the_library_the_sessions_and_the_deletion(db, client, login_as):
    member(db, ME)
    login_as(client, ME)

    response = client.get("/settings", headers=BROWSER)
    html = response.text

    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert '<form action="/games/refresh" method="post"' in html
    assert '<form action="/logout/others" method="post"' in html
    assert '<form action="/settings/delete" method="post"' in html
    assert "Type <strong>delete</strong> to confirm" in html
    assert 'name="confirmation"' in html and "required" in html
    # The list of sessions is a pop-up opened by a button.
    assert 'data-opens-dialog="sessions-dialog"' in html and '<dialog id="sessions-dialog"' in html
    assert '<script src="/static/js/open-dialog.js" defer></script>' in html
    # Both lists close when the dimmed area around them is clicked; the press must start there too, so selecting text and letting go outside keeps it open.
    # Whitespace is collapsed first: the owner's formatter (Prettier) wraps a long condition over several lines, and a pin must not depend on that.
    script = " ".join((Path(__file__).resolve().parents[2] / "app" / "static" / "js" / "open-dialog.js").read_text(encoding="utf-8").split())
    assert 'dialog.addEventListener("pointerdown"' in script and "dialog.close();" in script
    assert "pressedOutside && event.target === dialog && isOutside(dialog, event)" in script.replace("( ", "(").replace(" )", ")")


def test_the_name_and_the_account_id_are_on_the_main_page_and_not_repeated_here(db, client, login_as):
    """They moved on purpose (one place to keep secret).
    If they ever come back to the settings, this test is the one to change."""
    member(db, OTHER)
    member(db, ME)
    login_as(client, ME)

    settings_html = client.get("/settings", headers=BROWSER).text
    index = client.get("/", headers=BROWSER).text

    assert crud.get_account_id(db, ME) in index
    assert crud.get_account_id(db, ME) not in settings_html and crud.get_account_id(db, OTHER) not in settings_html
    assert 'id="account-id"' not in settings_html and "Logged in as" not in settings_html
    assert "account-id.js" not in settings_html


def test_log_out_on_all_devices_is_in_the_pop_up_on_the_row_of_the_close_button(db, client, login_as):
    member(db, ME)
    login_as(client, ME)

    html = client.get("/settings", headers=BROWSER).text

    dialog = html[html.index('<dialog id="sessions-dialog"') : html.index("</dialog>", html.index('<dialog id="sessions-dialog"'))]
    outside = html.replace(dialog, "")
    row = dialog[dialog.index('<div class="dialog-actions">') :]
    assert '<form action="/logout/others" method="post">' in row and "Close" in row
    assert row.index("/logout/others") < row.index("Close")  # Close is the last button
    assert "/logout/others" not in outside


def test_the_library_text_does_not_promise_a_fetch_rate(db, client, login_as):
    member(db, ME)
    login_as(client, ME)

    assert "every few minutes" not in client.get("/settings", headers=BROWSER).text


def test_the_page_says_how_many_browsers_are_logged_in(db, client, login_as):
    member(db, ME)
    login_as(client, ME)
    assert "1 browser is logged in" in client.get("/settings", headers=BROWSER).text

    crud.create_session(db, ME, "Safari on iOS", datetime.timedelta(days=30))

    assert "2 browsers are logged in" in client.get("/settings", headers=BROWSER).text


def test_the_page_says_when_the_library_was_last_fetched(db, client, login_as):
    member(db, ME)
    login_as(client, ME)
    assert "You haven't fetched your library yet." in client.get("/settings", headers=BROWSER).text

    db.execute(update(User).where(User.steamid == ME).values(last_synced_at=datetime.datetime(2026, 11, 3, 18, 5)))
    db.commit()
    html = client.get("/settings", headers=BROWSER).text

    assert "Last fetched from Steam on 03 November 2026, 18:05 UTC." in html


def test_the_main_page_links_to_settings(db, client, login_as):
    member(db, ME)
    login_as(client, ME)

    assert '<a class="btn" href="/settings">Settings</a>' in client.get("/", headers=BROWSER).text


def test_an_unknown_notice_shows_nothing(db, client, login_as):
    member(db, ME)
    login_as(client, ME)

    html = client.get("/settings?notice=<script>alert(1)</script>", headers=BROWSER).text

    # No message dialog (the page always contains the closed list of sessions, which is not a message), and nothing echoed back.
    assert "data-auto-open" not in html and "confirmation-failed-dialog" not in html and "<script>alert(1)</script>" not in html


# --- deleting --------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("body", [None, "", "confirmation=", "confirmation=yes", "confirmation=deleted", "other=delete", "confirmation=del%20ete"])
def test_a_wrong_or_missing_word_deletes_nothing(db, client, login_as, body):
    member(db, ME)
    login_as(client, ME)

    response = client.post("/settings/delete", content=body, headers={"content-type": "application/x-www-form-urlencoded"})

    assert response.status_code == 303 and response.headers["location"] == "/settings?notice=confirmation_failed"
    assert exists(db, ME) and wallpaper_path(ME).exists()
    assert len(db.scalars(select(UserGame).where(UserGame.steamid == ME)).all()) == 1


def test_the_failure_is_explained_in_a_dialog(db, client, login_as):
    member(db, ME)
    login_as(client, ME)

    html = client.get("/settings?notice=confirmation_failed", headers=BROWSER).text

    assert 'id="confirmation-failed-dialog"' in html and "so nothing was deleted" in html


@pytest.mark.parametrize("typed", ["delete", "DELETE", "  Delete  ", "delete%0A"])
def test_the_word_deletes_everything_about_the_account(db, client, login_as, typed):
    member(db, OTHER)
    member(db, ME)
    login_as(client, ME)

    response = client.post("/settings/delete", content=f"confirmation={typed}", headers={"content-type": "application/x-www-form-urlencoded"})

    assert response.status_code == 303 and response.headers["location"] == "/?notice=account_deleted"
    assert not exists(db, ME) and not wallpaper_path(ME).exists()
    assert db.scalars(select(UserGame).where(UserGame.steamid == ME)).all() == []


def test_deleting_leaves_other_accounts_alone(db, client, login_as):
    member(db, OTHER)
    member(db, ME)
    login_as(client, ME)

    client.post("/settings/delete", content="confirmation=delete", headers={"content-type": "application/x-www-form-urlencoded"})

    assert exists(db, OTHER) and wallpaper_path(OTHER).exists()
    assert len(db.scalars(select(UserGame).where(UserGame.steamid == OTHER)).all()) == 1


def test_after_deleting_this_browser_is_signed_out_and_the_person_is_told(db, client, login_as):
    member(db, ME)
    login_as(client, ME)

    response = client.post("/settings/delete", content="confirmation=delete", headers={"content-type": "application/x-www-form-urlencoded"})

    # The cookie is removed from this browser (not merely useless because its user is gone: it would still carry the SteamID around).
    cookie = response.headers["set-cookie"].lower()
    assert "session=null" in cookie and ("max-age=0" in cookie or "expires=thu, 01 jan 1970" in cookie)
    assert client.get("/settings", headers=BROWSER).status_code == 303  # no longer signed in
    html = client.get("/?notice=account_deleted", headers=BROWSER).text
    assert 'id="account-deleted-dialog"' in html and "Your account was deleted" in html
    assert "Sign in through Steam" in html


def test_a_cookie_on_another_device_stops_working_when_the_account_is_deleted(db, client, login_as):
    member(db, ME)
    login_as(client, ME)
    laptop = TestClient(app, follow_redirects=False)
    login_as(laptop, ME)
    assert laptop.get("/settings", headers=BROWSER).status_code == 200

    client.post("/settings/delete", content="confirmation=delete", headers={"content-type": "application/x-www-form-urlencoded"})

    assert laptop.get("/settings", headers=BROWSER).status_code == 303


def test_a_visitor_who_is_not_signed_in_cannot_delete_anyone(db, client):
    member(db, ME)

    response = client.post("/settings/delete", content="confirmation=delete", headers={"content-type": "application/x-www-form-urlencoded"})

    assert response.status_code == 303 and response.headers["location"] == "/"
    assert exists(db, ME)


def test_a_huge_body_is_not_read_beyond_the_limit(db, client, login_as):
    """The word has to be in the first kilobyte: a form that sends more than that is not ours."""
    member(db, ME)
    login_as(client, ME)

    response = client.post("/settings/delete", content="x=" + "a" * 5000 + "&confirmation=delete", headers={"content-type": "application/x-www-form-urlencoded"})

    assert response.headers["location"] == "/settings?notice=confirmation_failed" and exists(db, ME)


def test_a_failure_while_deleting_does_not_sign_the_person_out_or_pretend(db, client, login_as, monkeypatch):
    """If the erase raises, the person must not see "deleted": the error page is the honest answer, and the session stays."""
    member(db, ME)
    login_as(client, ME)

    def broken(db, steamid):
        raise RuntimeError("disk full")

    monkeypatch.setattr("app.routers.account_settings.erase_account", broken)
    quiet = TestClient(app, follow_redirects=False, raise_server_exceptions=False)
    quiet.cookies.update(client.cookies)

    response = quiet.post("/settings/delete", content="confirmation=delete", headers={"content-type": "application/x-www-form-urlencoded", "accept": "text/html"})

    assert response.status_code == 500 and exists(db, ME)
    assert quiet.get("/settings", headers=BROWSER).status_code == 200  # still signed in


# --- the signed-in devices ------------------------------------------------------------------------------------------------------------


def _forms_for_devices(html: str) -> list[str]:
    return re.findall(r'action="(/settings/devices/[^"]+/sign-out)"', html)


def test_the_page_lists_each_device_and_marks_this_one(db, client, login_as):
    member(db, ME)
    mine = login_as(client, ME, device="Firefox on Linux")
    other = crud.create_session(db, ME, "Safari on iOS", datetime.timedelta(days=30))

    html = client.get("/settings", headers=BROWSER).text

    assert "Firefox on Linux" in html and "Safari on iOS" in html
    # "This device" sits right after the name, on the same line, as plain text in the theme colour (no box).
    assert '<strong>Firefox on Linux</strong> <span class="device-current">This device</span>' in html
    assert html.count("This device") == 1
    # Only the OTHER device has a sign-out button: this one is what "Log out" on the main page is for.
    assert _forms_for_devices(html) == [f"/settings/devices/{other}/sign-out"]
    assert mine not in "".join(_forms_for_devices(html))


def _listed_devices(html: str) -> list[str]:
    return re.findall(r'<div class="device-name">\s*<strong>([^<]+)</strong>', html)


def test_this_device_is_first_and_the_others_follow_most_recently_used_first(db, client, login_as):
    member(db, ME)
    mine = login_as(client, ME, device="Firefox on Linux")
    now = crud.utcnow()
    for name, ago in (("Edge on Windows", datetime.timedelta(days=10)), ("Safari on iOS", datetime.timedelta(0)), ("Chrome on Android", datetime.timedelta(days=2))):
        crud.create_session(db, ME, name, datetime.timedelta(days=30), now=now - ago)
    # Used today, like the Safari one, but signed in the longest ago of all: by the sorting rules of the list alone it would come SECOND.
    # (Used long ago would not do as a test: the request itself refreshes this browser's day, see crud.touch_session.)
    db.execute(update(UserSession).where(UserSession.id == mine).values(last_used=now, created_at=now - datetime.timedelta(days=30)))
    db.commit()

    html = client.get("/settings", headers=BROWSER).text

    assert _listed_devices(html) == ["Firefox on Linux", "Safari on iOS", "Chrome on Android", "Edge on Windows"]


def test_the_list_never_shows_another_accounts_devices(db, client, login_as):
    member(db, ME)
    member(db, OTHER)
    login_as(client, ME)
    crud.create_session(db, OTHER, "Opera on Windows", datetime.timedelta(days=30))

    html = client.get("/settings", headers=BROWSER).text

    assert "Opera on Windows" not in html


def test_a_device_name_is_escaped_in_the_page(db, client, login_as):
    """The label comes from a header the client controls; even though describe_browser only ever yields fixed words, the template must not trust it."""
    member(db, ME)
    login_as(client, ME, device="<script>alert(1)</script>")

    html = client.get("/settings", headers=BROWSER).text

    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_signing_out_another_device_ends_that_login_and_keeps_this_one(db, client, login_as):
    member(db, ME)
    login_as(client, ME)
    phone = TestClient(app, follow_redirects=False)
    phone_sid = login_as(phone, ME, device="Chrome on Android")
    assert 'class="steam-signin"' not in phone.get("/", headers=BROWSER).text

    response = client.post(f"/settings/devices/{phone_sid}/sign-out")

    # Back to the settings with the list of sessions open again (js/open-dialog.js reads the #sessions), to sign out the next one.
    assert response.status_code == 303 and response.headers["location"] == "/settings#sessions"
    assert 'class="steam-signin"' in phone.get("/", headers=BROWSER).text  # the phone is signed out
    assert client.get("/settings", headers=BROWSER).status_code == 200  # this browser is not
    assert "Chrome on Android" not in client.get("/settings", headers=BROWSER).text


def test_signing_out_this_device_from_the_list_behaves_like_log_out(db, client, login_as):
    member(db, ME)
    mine = login_as(client, ME)

    response = client.post(f"/settings/devices/{mine}/sign-out")

    assert response.status_code == 303 and response.headers["location"] == "/"
    assert any(h.startswith("session=null") for h in response.headers.get_list("set-cookie"))
    assert crud.list_sessions(db, ME) == []


def test_nobody_can_sign_out_someone_elses_device(db, client, login_as):
    member(db, ME)
    member(db, OTHER)
    login_as(client, ME)
    theirs = crud.create_session(db, OTHER, "Opera on Windows", datetime.timedelta(days=30))

    response = client.post(f"/settings/devices/{theirs}/sign-out")

    assert response.status_code == 303
    assert [s.id for s in crud.list_sessions(db, OTHER)] == [theirs]


def test_signing_out_an_unknown_device_changes_nothing(db, client, login_as):
    member(db, ME)
    login_as(client, ME)

    response = client.post("/settings/devices/no-such-id/sign-out")

    assert response.status_code == 303 and response.headers["location"] == "/settings#sessions"
    assert len(crud.list_sessions(db, ME)) == 1


def test_a_visitor_who_is_not_signed_in_cannot_sign_out_a_device(db, client):
    member(db, ME)
    sid = crud.create_session(db, ME, "Opera on Windows", datetime.timedelta(days=30))

    response = client.post(f"/settings/devices/{sid}/sign-out")

    assert response.headers["location"] == "/"
    assert [s.id for s in crud.list_sessions(db, ME)] == [sid]


def test_signing_out_a_device_is_not_available_through_a_link(db, client, login_as):
    member(db, ME)
    login_as(client, ME)
    sid = crud.create_session(db, ME, "Opera on Windows", datetime.timedelta(days=30))

    assert client.get(f"/settings/devices/{sid}/sign-out").status_code == 405
    assert len(crud.list_sessions(db, ME)) == 2


def test_log_out_everywhere_is_still_on_the_page(db, client, login_as):
    member(db, ME)
    login_as(client, ME)

    assert '<form action="/logout/others" method="post"' in client.get("/settings", headers=BROWSER).text


def test_the_account_deletion_removes_the_devices_too(db, client, login_as):
    member(db, ME)
    login_as(client, ME)
    crud.create_session(db, ME, "Opera on Windows", datetime.timedelta(days=30))

    client.post("/settings/delete", content="confirmation=delete", headers={"content-type": "application/x-www-form-urlencoded"})

    assert crud.list_sessions(db, ME) == []
