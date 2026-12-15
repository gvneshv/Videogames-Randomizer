"""`POST /games/{appid}/content-flags` and the `content_flags` part of `GET /games/{appid}/details`.

DoesTheDogDie is replaced by a stub on `app.doesthedogdie.client.look_up`, so nothing touches the network;
`state["calls"]` tells "served from the stored copy" from "asked again".
"""

import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.db import crud
from app.db.models import Game, GameContentFlag
from app.db.session import Base, get_db
from app.doesthedogdie import client as ddd
from app.doesthedogdie import logic
from app.main import app
from app.routers import game_details
from app.steam.client import Game as SteamGame
from app.steam.client import StoreDetails, StoreItem, WishlistEntry

ME = "76561198000000001"
DETAILS = StoreDetails(10, "Crowbar time.", datetime.datetime(2004, 11, 16), True, False, True, 3, (), (19,))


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
def ddd_stub(monkeypatch):
    monkeypatch.setattr(settings, "doesthedogdie_api_key", "test-ddd-key")
    state = {"calls": [], "error": None, "item_id": 77, "votes": {topic: (0, 0) for topic in logic.ALL_TOPIC_IDS} | {165: (9, 1), 214: (0, 5)}}

    async def fake_look_up(name, year):
        state["calls"].append((name, year))
        if state["error"]:
            raise state["error"]
        return ddd.FlagResult(state["item_id"], {topic: logic.TopicVotes(*votes) for topic, votes in state["votes"].items()})

    monkeypatch.setattr(ddd, "look_up", fake_look_up)

    async def fake_details(appid):
        return DETAILS

    async def fake_tier(appid):
        return None

    async def fake_tags():
        return {19: "Action"}

    async def fake_page(appid):
        return None

    monkeypatch.setattr(game_details, "get_store_page", fake_page)

    monkeypatch.setattr(game_details, "get_store_details", fake_details)
    monkeypatch.setattr(game_details, "get_protondb_tier", fake_tier)
    monkeypatch.setattr(game_details, "get_tag_names", fake_tags)
    return state


@pytest.fixture
def client(db, ddd_stub, login_as):
    crud.get_or_create_user(db, ME)
    crud.upsert_owned_games(db, ME, [SteamGame(appid=10, name="Half-Life")])
    crud.sync_wishlist(db, ME, [WishlistEntry(30, 0, None)], [StoreItem(30, "Wanted", None)], cap=100)
    db.add(Game(appid=99, name="Somebody else's"))
    db.commit()
    app.dependency_overrides[get_db] = lambda: db
    c = TestClient(app, follow_redirects=False)
    login_as(c, ME)
    yield c
    app.dependency_overrides.clear()


def test_pressing_the_button_asks_by_name_and_the_games_year_and_stores_the_answer(client, ddd_stub, db):
    client.get("/games/10/details")  # opening the card stores the release date the year comes from

    response = client.post("/games/10/content-flags")

    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is True
    assert body["topics"] == {"spiders": {"state": "reported", "yes": 9, "no": 1}, "snakes": {"state": "absent", "yes": 0, "no": 5}, "other": {"state": "nodata", "creatures": {key: {"state": "nodata"} for key in logic.OTHER_CREATURES}}}
    assert ddd_stub["calls"] == [("Half-Life", 2004)]
    rows = {r.topic_id: (r.yes, r.no, r.ddd_item_id) for r in db.scalars(select(GameContentFlag))}
    assert rows == {topic: (0, 0, 77) for topic in logic.ALL_TOPIC_IDS} | {165: (9, 1, 77), 214: (0, 5, 77)}


def test_a_second_press_is_served_from_the_stored_copy(client, ddd_stub):
    client.post("/games/10/content-flags")
    again = client.post("/games/10/content-flags")

    assert again.status_code == 200 and again.json()["topics"]["spiders"]["state"] == "reported"
    assert len(ddd_stub["calls"]) == 1


def test_a_copy_without_a_topic_added_since_is_asked_for_again(client, ddd_stub, db):
    client.post("/games/10/content-flags")
    db.execute(delete(GameContentFlag).where(GameContentFlag.topic_id == 409))  # as stored before rats had a line
    db.commit()

    assert client.get("/games/10/details").json()["content_flags"]["topics"] is None  # the button again, not "nobody voted"
    client.post("/games/10/content-flags")

    assert len(ddd_stub["calls"]) == 2


def test_a_copy_older_than_the_limit_is_asked_for_again(client, ddd_stub, db):
    client.post("/games/10/content-flags")
    old = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) - datetime.timedelta(days=logic.FLAGS_MAX_AGE_DAYS, minutes=1)
    for row in db.scalars(select(GameContentFlag)):
        row.fetched_at = old
    db.commit()
    ddd_stub["votes"][214] = (6, 0)

    refreshed = client.post("/games/10/content-flags")

    assert len(ddd_stub["calls"]) == 2
    assert refreshed.json()["topics"]["snakes"]["state"] == "reported"
    assert {r.yes for r in db.scalars(select(GameContentFlag).where(GameContentFlag.topic_id == 214))} == {6}  # replaced, not added to


def test_a_press_also_deletes_other_games_copies_that_are_past_the_limit(client, ddd_stub, db):
    client.post("/games/30/content-flags")  # the wishlist game, checked first
    for row in db.scalars(select(GameContentFlag)):
        row.fetched_at = datetime.datetime(2020, 1, 1)
    db.commit()

    client.post("/games/10/content-flags")

    assert {row.appid for row in db.scalars(select(GameContentFlag))} == {10}


def test_the_answer_names_their_page_only_when_one_was_found(client, ddd_stub):
    """The card links to the game's page on DoesTheDogDie.com ("check yourself"), so a game with no page there must not get an id to link to."""
    first = client.post("/games/10/content-flags").json()
    assert first["item"] == 77
    assert client.post("/games/10/content-flags").json()["item"] == 77  # and from the stored copy



def test_an_unlisted_game_gets_no_page_to_link_to(client, ddd_stub):
    ddd_stub["item_id"] = None

    assert client.post("/games/10/content-flags").json()["item"] is None
    assert client.post("/games/10/content-flags").json()["item"] is None  # the stored copy
    assert client.get("/games/10/details").json()["content_flags"]["item"] is None


def test_a_game_that_was_found_but_has_no_votes_is_nodata_not_unlisted(client, ddd_stub):
    ddd_stub["votes"] = {topic: (0, 0) for topic in logic.ALL_TOPIC_IDS}  # item_id stays 77: their page exists, nobody has voted

    first = client.post("/games/10/content-flags")
    stored = client.get("/games/10/details")

    assert {t["state"] for t in first.json()["topics"].values()} == {"nodata"}
    assert {t["state"] for t in stored.json()["content_flags"]["topics"].values()} == {"nodata"}


def test_no_match_is_stored_as_zero_votes_so_it_is_not_asked_again(client, ddd_stub, db):
    ddd_stub["item_id"] = None
    ddd_stub["votes"] = {topic: (0, 0) for topic in logic.ALL_TOPIC_IDS}

    first = client.post("/games/10/content-flags")

    assert {t["state"] for t in first.json()["topics"].values()} == {"unlisted"}  # not found there is not the same as "found, nobody voted"
    second = client.post("/games/10/content-flags")
    assert {t["state"] for t in second.json()["topics"].values()} == {"unlisted"}  # and the stored copy says it too
    assert len(ddd_stub["calls"]) == 1
    assert {r.ddd_item_id for r in db.scalars(select(GameContentFlag))} == {None}
    assert len(db.scalars(select(GameContentFlag)).all()) == len(logic.ALL_TOPIC_IDS)


def test_a_wishlist_game_can_be_checked_too(client, ddd_stub, db):
    assert client.post("/games/30/content-flags").status_code == 200
    assert ddd_stub["calls"][0][0] == "Wanted"


def test_a_game_that_is_not_the_persons_is_a_404_and_nothing_is_asked(client, ddd_stub):
    assert client.post("/games/99/content-flags").status_code == 404
    assert client.post("/games/12345/content-flags").status_code == 404
    assert ddd_stub["calls"] == []


def test_signed_out_is_a_401(client, ddd_stub):
    client.cookies.clear()

    assert client.post("/games/10/content-flags").status_code == 401
    assert ddd_stub["calls"] == []


def test_without_a_key_the_feature_is_off_everywhere(client, ddd_stub, monkeypatch):
    monkeypatch.setattr(settings, "doesthedogdie_api_key", "")

    response = client.post("/games/10/content-flags")
    details = client.get("/games/10/details").json()

    assert response.status_code == 404 and response.json()["detail"] == "disabled"
    assert details["content_flags"] == {"enabled": False, "topics": None}
    assert ddd_stub["calls"] == []


def test_an_outage_is_a_503_that_stores_nothing(client, ddd_stub, db):
    ddd_stub["error"] = ddd.ContentFlagsUnavailable("HTTP 500")

    response = client.post("/games/10/content-flags")

    assert response.status_code == 503 and response.json()["detail"] == "unavailable"
    assert "HTTP 500" not in response.text
    assert db.scalars(select(GameContentFlag)).all() == []
    ddd_stub["error"] = None
    assert client.post("/games/10/content-flags").status_code == 200  # and the next press can succeed


def test_the_details_answer_has_the_button_state_then_the_stored_badges_and_never_asks_them(client, ddd_stub):
    before = client.get("/games/10/details").json()["content_flags"]
    client.post("/games/10/content-flags")
    after = client.get("/games/10/details").json()["content_flags"]

    assert before == {"enabled": True, "topics": None, "item": None}
    assert after["enabled"] is True and after["topics"]["spiders"]["state"] == "reported"
    assert after["item"] == 77  # the stored copy keeps the page's id, so the details answer can link to it too
    assert len(ddd_stub["calls"]) == 1  # only the press asked


def test_a_stale_copy_is_not_shown_in_the_details(client, ddd_stub, db):
    client.post("/games/10/content-flags")
    for row in db.scalars(select(GameContentFlag)):
        row.fetched_at = datetime.datetime(2020, 1, 1)
    db.commit()

    assert client.get("/games/10/details").json()["content_flags"]["topics"] is None


def test_the_button_has_its_own_rate_limit(client, ddd_stub):
    codes = [client.post("/games/10/content-flags").status_code for _ in range(12)]

    assert codes[:10] == [200] * 10 and 429 in codes[10:]