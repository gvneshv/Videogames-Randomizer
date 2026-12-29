"""Every message the site shows is a dialog with a "Got it" button (templates/_dialogs.html), never an inline paragraph.

These tests read the HTML the server sends.
What the browser does with it (opening as a modal, closing on "Got it", clearing `?notice=` from the address) lives in two scripts that have no automated tests.
"""

import html as htmllib
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import crud
from app.db.session import Base, get_db
from app.main import app
from app.steam.client import Game as SteamGame

BROWSER = {"accept": "text/html"}
TEMPLATES = Path(__file__).resolve().parents[2] / "app" / "templates"

# (address, dialog id, title, a phrase from the body)
NOTICE_DIALOGS = [
    ("/?notice=sync_cooldown&wait=7", "sync-cooldown-dialog", "Too soon to fetch again", "again in about 7 min"),
    ("/?notice=sync_busy", "sync-busy-dialog", "We're busy right now", "try fetching again in a minute"),
    ("/?notice=steam_unavailable", "steam-unavailable-dialog", "Steam isn't answering", "Nothing was lost"),
]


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
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def member(client, db, login_as):
    """A logged-in client whose library is empty."""
    crud.get_or_create_user(db, "steam1")
    login_as(client, "steam1")
    return client


@pytest.fixture
def member_with_games(member, db):
    crud.upsert_owned_games(db, "steam1", [SteamGame(appid=10, name="Half-Life"), SteamGame(appid=20, name="Portal")])
    return member


def text_of(response) -> str:
    """The page as plain text: Jinja escapes the apostrophe in a macro argument (We&#39;re), so compare after unescaping."""
    return htmllib.unescape(response.text)


def dialogs_in(page: str) -> list[str]:
    return re.findall(r"<dialog\b.*?</dialog>", page, flags=re.DOTALL)


def auto_open_dialogs_in(page: str) -> list[str]:
    return [d for d in dialogs_in(page) if "data-auto-open" in d]


@pytest.mark.parametrize(("address", "dialog_id", "title", "phrase"), NOTICE_DIALOGS, ids=["cooldown", "busy", "steam-down"])
def test_a_notice_is_one_modal_dialog_with_a_got_it_button(member, address, dialog_id, title, phrase):
    page = text_of(member.get(address, headers=BROWSER))

    shown = auto_open_dialogs_in(page)
    assert len(shown) == 1
    assert f'<dialog id="{dialog_id}" class="dialog"' in shown[0]
    assert "data-auto-open open>" in shown[0]  # visible even without script; auto-open-dialog.js reopens it as a modal
    assert f">{title}</h2>" in shown[0]
    assert phrase in shown[0]
    assert '<form method="dialog"><button class="btn btn-primary">Got it</button></form>' in shown[0]
    assert '<script src="/static/js/auto-open-dialog.js" defer></script>' in page


@pytest.mark.parametrize("address", [a for a, *_ in NOTICE_DIALOGS])
def test_a_notice_leaves_no_inline_message_behind(member, address):
    page = member.get(address, headers=BROWSER).text

    assert 'class="hint"' not in page
    assert 'class="error"' not in page


def test_a_failed_login_is_a_dialog_and_the_sign_in_button_is_still_there(client):
    page = text_of(client.get("/?notice=login_failed", headers=BROWSER))

    shown = auto_open_dialogs_in(page)
    assert len(shown) == 1
    assert 'id="login-failed-dialog"' in shown[0]
    assert "Steam login didn't go through" in shown[0]
    assert 'class="steam-signin"' in page
    assert 'class="error"' not in page


def test_a_logged_out_visitor_is_not_shown_messages_about_a_library_they_do_not_have(client):
    for address, *_ in NOTICE_DIALOGS:
        assert "data-auto-open" not in client.get(address, headers=BROWSER).text


WISHLIST_OUTCOME_DIALOGS = [
    ("/?wishlist=unreadable", "wishlist-outcome-dialog", "Wishlist not updated", "Your library is up to date. Steam didn't let us read your wishlist, so it was left as it was."),
    ("/?wishlist=unavailable", "wishlist-outcome-dialog", "Wishlist not updated", "Steam stopped answering before your wishlist could be updated"),
    ("/?wishlist=truncated", "wishlist-trimmed-dialog", "Wishlist trimmed", "only the 1000 most recently added are kept"),
]


@pytest.mark.parametrize(("address", "dialog_id", "title", "phrase"), WISHLIST_OUTCOME_DIALOGS, ids=["unreadable", "unavailable", "truncated"])
def test_a_wishlist_that_was_not_a_plain_success_is_one_dialog_of_its_own(member, address, dialog_id, title, phrase):
    shown = auto_open_dialogs_in(text_of(member.get(address, headers=BROWSER)))

    assert len(shown) == 1
    assert f'<dialog id="{dialog_id}" class="dialog"' in shown[0]
    assert f">{title}</h2>" in shown[0]
    assert phrase in " ".join(shown[0].split())  # the browser collapses the line breaks the template leaves between sentences, so the test does too


def test_the_wishlist_sentence_joins_the_librarys_dialog_instead_of_opening_a_second_one(member):
    shown = auto_open_dialogs_in(text_of(member.get("/?notice=sync_hid&count=2&wishlist=unreadable", headers=BROWSER)))

    assert len(shown) == 1
    assert 'id="sync-hid-dialog"' in shown[0]
    assert "2 games are no longer in your Steam library" in shown[0]
    assert "Steam didn't let us read your wishlist" in shown[0]


def test_an_unknown_wishlist_outcome_shows_nothing(member):
    assert "data-auto-open" not in member.get("/?wishlist=anything", headers=BROWSER).text


def test_a_logged_out_visitor_is_not_shown_the_wishlist_outcome(client):
    assert "data-auto-open" not in client.get("/?wishlist=unreadable", headers=BROWSER).text


def test_an_ordinary_visit_opens_no_dialog(member_with_games):
    page = member_with_games.get("/", headers=BROWSER).text

    assert "data-auto-open" not in page


def test_the_save_error_dialog_is_ready_but_closed_on_the_library_page(member_with_games):
    """library.js opens it when Apply fails; it must not be open on load, and the sentences it shows come from the data-* attributes."""
    page = member_with_games.get("/", headers=BROWSER).text

    assert '<dialog id="save-error-dialog" class="dialog" aria-labelledby="save-error-dialog-title">' in page
    assert 'id="save-error-text"' in page
    for attribute in ("data-error=", "data-expired=", "data-rate-limited="):
        assert attribute in page


# The folder pop-ups are not messages: they ask the person something (which folders, which games, delete or not), so their way out says that instead of "Got it".
# The game card is not a message either:
# it is a small page about one game, and it closes with "Close"
# (so do its larger view of a screenshot and its list of other creatures, and the small dialog of an achievement).
FOLDER_DIALOG_BUTTONS = {
    "folder-picker-dialog": ">Done</button>",
    "folder-games-dialog": 'id="folder-games-cancel"',
    "folder-delete-dialog": 'id="folder-delete-cancel"',
    "game-card-dialog": 'id="game-card-close"',
    "game-card-lightbox": 'id="game-card-lightbox-close"',
    "game-card-creatures": 'id="game-card-creatures-close"',
    "game-card-dlc": 'id="game-card-dlc-close"',
    "achievement-dialog": 'id="achievement-dialog-close"',
}


def _dialog_id(dialog: str) -> str:
    found = re.search(r'<dialog id="([\w-]+)"', dialog)
    assert found, "a dialog without an id"
    return found.group(1)


def test_every_dialog_on_a_page_can_be_dismissed_with_got_it_or_its_own_way_out(member_with_games):
    page = member_with_games.get("/?notice=sync_busy", headers=BROWSER).text

    found = dialogs_in(page)
    assert len(found) >= 3  # the notice, "Changes not applied" and the save-error dialog
    for dialog in found:
        own = FOLDER_DIALOG_BUTTONS.get(_dialog_id(dialog))
        assert (own or ">Got it</button>") in dialog
    assert {_dialog_id(dialog) for dialog in found} >= set(FOLDER_DIALOG_BUTTONS)


def test_no_template_has_an_inline_message_paragraph():
    """Messages are dialogs (see _dialogs.html), so `class="error"` has no place in a template and `class="hint"` is only for the search's empty state."""
    offenders = []
    for path in sorted(TEMPLATES.glob("*.html")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if 'class="error"' in line or ('class="hint"' in line and 'id="no-matches"' not in line):
                offenders.append(f"{path.name}:{number}")

    assert offenders == []