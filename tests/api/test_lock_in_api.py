"""Lock me in over HTTP: the two endpoints, the refused pick, the completed answer, and what the page shows for a locked game."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.db import crud
from app.db.session import Base, get_db
from app.main import app
from app.steam.client import Game as SteamGame

BROWSER = {"accept": "text/html"}
ME = "76561198000000001"
ROOT = Path(__file__).resolve().parents[2]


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
def client(db, login_as):
    crud.get_or_create_user(db, ME)
    crud.upsert_owned_games(db, ME, [SteamGame(appid=n, name=f"Game {n}") for n in (10, 20, 30)])
    app.dependency_overrides[get_db] = lambda: db
    c = TestClient(app, follow_redirects=False)
    login_as(c, ME)
    yield c
    app.dependency_overrides.clear()


def test_both_endpoints_need_a_login(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        anonymous = TestClient(app)
        assert anonymous.post("/games/10/lock").status_code == 401
        assert anonymous.delete("/games/10/lock").status_code == 401
    finally:
        app.dependency_overrides.clear()


def test_locking_a_game_answers_with_what_is_locked(client):
    response = client.post("/games/20/lock")

    assert response.status_code == 200 and response.json() == {"locked": [20]}


@pytest.mark.parametrize("first, second, status, code", [(20, 20, 409, "already_locked"), (20, 30, 409, "lock_full"), (None, 99, 404, "not_found")])
def test_a_lock_that_cannot_be_made_says_why(client, first, second, status, code):
    if first:
        client.post(f"/games/{first}/lock")

    response = client.post(f"/games/{second}/lock")

    assert response.status_code == status and response.json()["detail"] == code


def test_a_completed_game_cannot_be_locked(client):
    client.post("/games/completed", json={"complete": [10]})

    assert client.post("/games/10/lock").json()["detail"] == "completed"


def test_the_library_pick_is_refused_while_locked_and_names_the_game(client):
    client.post("/games/20/lock")

    response = client.post("/randomize")

    assert response.status_code == 409
    assert response.json() == {"detail": "locked_in", "games": ["Game 20"]}


def test_the_pick_works_again_once_the_game_is_completed_and_that_counts_as_kept(client):
    client.post("/games/20/lock")

    done = client.post("/games/completed", json={"complete": [20]}).json()

    assert done["released"] == [20] and done["kept"] == 1
    assert client.post("/randomize").status_code == 200


def test_completing_another_game_does_not_open_the_randomizer(client):
    client.post("/games/20/lock")

    done = client.post("/games/completed", json={"complete": [10]}).json()

    assert done["released"] == [] and done["kept"] == 0
    assert client.post("/randomize").status_code == 409  # "locking in does not mean other games cannot be completed", and does not free the lock either


def test_breaking_the_promise_opens_the_randomizer_and_counts_it(client):
    client.post("/games/20/lock")

    assert client.delete("/games/20/lock").json() == {"broken": 1}
    assert client.post("/randomize").status_code == 200
    assert client.delete("/games/20/lock").json()["detail"] == "not_locked"


def test_the_wishlists_pick_is_not_part_of_the_lock(client):
    client.post("/games/20/lock")

    assert client.post("/wishlist/pick").status_code != 409


def test_the_page_puts_the_locked_game_first_with_its_mark_and_shows_the_tally(client):
    client.post("/games/30/lock")
    html = client.get("/", headers=BROWSER).text
    library = html.split('id="library"')[1].split("</ul>")[0]

    names = re.findall(r'<span class="game-name"[^>]*>(Game \d+)</span>', library)
    assert names == ["Game 30", "Game 10", "Game 20"]
    assert 'class="locked-in" data-rank="2"' in library
    assert re.search(r'id="promises"[^>]*data-kept="0" data-broken="0"[^>]* hidden>', html)

    client.delete("/games/30/lock")
    again = client.get("/", headers=BROWSER).text
    assert 'class="locked-in"' not in again.split('id="library"')[1].split("</ul>")[0]
    assert re.search(r'id="promises"[^>]*data-broken="1"', again) and not re.search(r'id="promises"[^>]* hidden>', again)
    assert ">Promises kept: 0. Broken: 1.</p>" in again  # the wording is pinned: two sentences, the number last, a full stop
    assert 'data-format="Promises kept: {kept}. Broken: {broken}."' in again


def test_hiding_the_locked_game_is_a_broken_promise_and_the_answer_carries_the_tally(client, db):
    client.post("/games/30/lock")

    response = client.post("/games/hidden", json={"hide": [30]})

    assert response.status_code == 200 and response.json()["broken"] == 1
    assert crud.get_promises(db, ME) == (0, 1) and crud.get_locked_games(db, ME) == []
    assert client.post("/games/hidden", json={"hide": [10]}).json()["broken"] == 1  # hiding a game that was not locked leaves the tally alone


def test_the_notice_after_a_fetch_says_a_lost_locked_game_counts_as_broken(client):
    one = client.get("/?notice=sync_hid&count=1&broken=1", headers=BROWSER).text
    several = client.get("/?notice=sync_hid&count=3&broken=2", headers=BROWSER).text
    plain = client.get("/?notice=sync_hid&count=1", headers=BROWSER).text

    assert "so that counts as a broken promise." in one
    assert "so that counts as 2 broken promises." in several
    assert "locked yourself in with" not in plain.split("sync-hid-dialog")[1].split("</dialog>")[0]  # the page's own lock texts also say "broken promise"
    junk = client.get("/?notice=sync_hid&count=1&broken=%3Cb%3E", headers=BROWSER).text
    assert "so that counts as" not in junk and "<b>" not in junk.split("sync-hid-dialog")[1].split("</dialog>")[0]  # junk is ignored, never echoed


def test_the_scripts_and_texts_are_in_step(client):
    html = client.get("/", headers=BROWSER).text
    card = (ROOT / "app" / "static" / "js" / "game-card.js").read_text(encoding="utf-8")
    library = (ROOT / "app" / "static" / "js" / "library.js").read_text(encoding="utf-8")
    wishlist = (ROOT / "app" / "static" / "js" / "wishlist.js").read_text(encoding="utf-8")
    for attribute in ("data-lock-in=", "data-lock-break=", "data-lock-break-sure=", "data-lock-saved=", "data-lock-broken=", "data-lock-full=", "data-lock-completed=", "data-lock-error=",
                      "data-title-locked-in=", "data-locked-in="):
        assert attribute in html, attribute
    for key in ("lockIn", "lockBreak", "lockBreakSure", "lockSaved", "lockBroken", "lockFull", "lockCompleted", "lockError"):
        assert f"text.{key}" in card, key
    assert "text.titleLockedIn" in wishlist and "text.lockedIn" in wishlist and 'result.body.detail === "locked_in"' in wishlist
    # the game card only offers the lock for a library game that is not completed, and breaking needs a second press
    assert 'lockRow.closest("#library")' in card and 'lockRow.classList.contains("completed")' in card
    assert "if (locked && !lockSure) {" in card and 'method: locked ? "DELETE" : "POST",' in card
    # the library re-places a row when its lock changes, and ends the lock of a completed game by the server's word
    assert "Number(b.locked) - Number(a.locked)" in library and 'document.addEventListener("library:lock"' in library
    assert "data.released.indexOf(appid) !== -1" in library
    # hiding a locked game is a broken promise: the Hide handler hands the server's new total to the same function that draws the tally
    assert "setTally(undefined, data.broken);" in library and "function setTally(kept, broken) {" in library


def test_the_page_counts_a_locked_game_out_of_the_pool_and_disables_its_tick(client):
    before = client.get("/", headers=BROWSER).text
    client.post("/games/20/lock")
    html = client.get("/", headers=BROWSER).text
    library = html.split('id="library"')[1].split("</ul>")[0]

    assert re.search(r'<input type="checkbox" value="20" autocomplete="off" checked disabled>', library)
    assert re.search(r'<input type="checkbox" value="10" autocomplete="off" checked>', library)
    assert 'id="selected-count"' in before  # the counter itself is filled by library.js from the rows: it must skip the disabled locked one


def test_the_card_shows_a_sign_while_the_game_is_locked_in(client):
    html = client.get("/", headers=BROWSER).text
    card = (ROOT / "app" / "static" / "js" / "game-card.js").read_text(encoding="utf-8")
    css = client.get("/static/css/library.css").text

    assert 'id="game-card-locked" class="gc-locked" hidden' in html and "data-locked-sign=" in html and "data-status-locked=" in html
    assert 'lockedSign.hidden = !locked;' in card and "text.statusLocked" in card
    assert ".gc-locked {" in css and ".gc-locked[hidden] { display: none; }" in css
    library = (ROOT / "app" / "static" / "js" / "library.js").read_text(encoding="utf-8")
    assert "return row.box.checked && !outOfPool(row);" in library and "return !outOfPool(row);" in library
    assert "row.box.disabled = locked || row.done;" in library