"""`GET /games/{appid}/details` over HTTP: access, cache, refresh, outages and the shape of the answer.

Steam, ProtonDB and the tag list are replaced by stubs on `app.routers.game_details`, so nothing touches the network.
`calls` counts what each stub was asked, which is how "served from the cache" and "refetched" are told apart.
"""

import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import crud
from app.db.models import Game, GameDetails, SteamTag
from app.db.session import Base, get_db
from app.main import app
from app.routers import game_details
from app.steam.client import Game as SteamGame
from app.steam.client import SteamUnavailableError, StoreDetails, StoreItem, WishlistEntry

ME = "76561198000000001"
OTHER = "76561198000000002"
DETAILS = StoreDetails(10, "Crowbar time.", datetime.datetime(2004, 11, 16), True, False, True, 3, ("steam/apps/10/ss_a.jpg?t=1",), (19, 1685))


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
def steam(monkeypatch):
    state = {"details": DETAILS, "error": None, "tier": "gold", "tags": {19: "Action", 1685: "Co-op"}, "tags_error": None, "details_calls": 0, "tag_calls": 0, "tier_calls": 0, "page": None, "page_calls": 0,
             "dlc_names": {501: "Expansion One", 502: "Soundtrack"}, "dlc_error": None, "dlc_calls": [],
             "dlc_images": {501: "steam/apps/501/abc123/header.jpg"}}

    async def fake_details(appid):
        state["details_calls"] += 1
        if state["error"]:
            raise state["error"]
        return state["details"]

    async def fake_tier(appid):
        state["tier_calls"] += 1
        return state["tier"]

    async def fake_tags():
        state["tag_calls"] += 1
        if state["tags_error"]:
            raise state["tags_error"]
        return state["tags"]

    monkeypatch.setattr(game_details, "get_store_details", fake_details)
    async def fake_page(appid):
        state["page_calls"] += 1
        return state["page"]

    monkeypatch.setattr(game_details, "get_store_page", fake_page)

    async def fake_items(appids, with_assets=False):
        assert with_assets  # the images are what the pop-up needs besides the names
        state["dlc_calls"].append(list(appids))
        if state["dlc_error"]:
            raise state["dlc_error"]
        return [StoreItem(appid, state["dlc_names"].get(appid), None, header_path=state["dlc_images"].get(appid)) for appid in appids if appid in state["dlc_names"]]

    monkeypatch.setattr(game_details, "get_store_items", fake_items)
    monkeypatch.setattr(game_details, "get_protondb_tier", fake_tier)
    monkeypatch.setattr(game_details, "get_tag_names", fake_tags)
    monkeypatch.setattr(game_details, "_tags_asked_at", None)
    return state


@pytest.fixture
def client(db, steam, login_as):
    for steamid in (ME, OTHER):
        crud.get_or_create_user(db, steamid)
    crud.upsert_owned_games(db, ME, [SteamGame(appid=10, name="Half-Life")])
    crud.sync_wishlist(db, ME, [WishlistEntry(30, 0, None)], [StoreItem(30, "Wanted", None)], cap=100)
    db.add(Game(appid=99, name="Somebody else's"))  # a real game that is in nobody's library here
    db.commit()
    app.dependency_overrides[get_db] = lambda: db
    c = TestClient(app, follow_redirects=False)
    login_as(c, ME)
    yield c
    app.dependency_overrides.clear()


def test_a_first_open_fetches_and_the_answer_has_the_cards_fields(client, steam):
    response = client.get("/games/10/details")

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Half-Life" and body["description"] == "Crowbar time." and body["release_year"] == 2004
    assert body["platforms"] == {"windows": True, "mac": False, "linux": True}
    assert body["deck"] == "verified" and body["protondb"] == "gold"
    assert body["cover"] == "https://cdn.cloudflare.steamstatic.com/steam/apps/10/library_600x900.jpg"
    assert body["cover_fallback"] == "https://cdn.cloudflare.steamstatic.com/steam/apps/10/header.jpg"
    assert body["cover_more"] == []  # Steam named no covers for this game: the page keeps the fixed addresses
    assert body["screenshots"] == ["https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/10/ss_a.jpg?t=1"]
    assert body["tags"] == ["Action", "Co-op"]
    assert steam["details_calls"] == 1 and steam["tier_calls"] == 1 and steam["tag_calls"] == 1


def test_the_covers_steam_names_are_sent_for_the_games_the_fixed_addresses_do_not_reach(client, steam):
    """A newer game's images sit in a hash-named folder: the page can only find them through the paths Steam gave."""
    steam["details"] = DETAILS._replace(cover_paths=("steam/apps/10/abc123/library_600x900.jpg?t=5", "steam/apps/10/abc123/header.jpg?t=5"))

    body = client.get("/games/10/details").json()

    assert body["cover_more"] == [
        "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/10/abc123/library_600x900.jpg?t=5",
        "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/10/abc123/header.jpg?t=5",
    ]
    assert body["cover"].endswith("/steam/apps/10/library_600x900.jpg")  # the fixed address is still first: it is the one that is already loading


def test_the_answer_may_be_kept_by_the_persons_own_browser_only(client, steam):
    """`private`: access is per account, so a shared cache must not store it; an hour spares the requests of reopening cards in one sitting."""
    response = client.get("/games/10/details")

    assert response.headers["Cache-Control"] == "private, max-age=3600"
    assert "Cache-Control" not in client.get("/games/999/details").headers  # a 404 is not worth keeping


def test_a_second_open_comes_from_the_cache_and_asks_nobody(client, steam):
    client.get("/games/10/details")

    again = client.get("/games/10/details")

    assert again.status_code == 200 and again.json()["description"] == "Crowbar time."
    assert (steam["details_calls"], steam["tier_calls"], steam["tag_calls"]) == (1, 1, 1)


def test_a_copy_older_than_the_limit_is_fetched_again(client, steam, db):
    client.get("/games/10/details")
    row = db.get(GameDetails, 10)
    assert row is not None
    row.fetched_at = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) - datetime.timedelta(days=game_details.DETAILS_MAX_AGE_DAYS, minutes=1)
    db.commit()
    steam["details"] = DETAILS._replace(short_description="New text.")

    body = client.get("/games/10/details").json()

    assert body["description"] == "New text." and steam["details_calls"] == 2
    client.get("/games/10/details")
    assert steam["details_calls"] == 2  # the refetch re-stamped the row, so the next open is a cache hit again


def test_a_copy_just_inside_the_limit_is_still_served(client, steam, db):
    client.get("/games/10/details")
    row = db.get(GameDetails, 10)
    assert row is not None
    row.fetched_at = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) - datetime.timedelta(days=game_details.DETAILS_MAX_AGE_DAYS) + datetime.timedelta(minutes=5)
    db.commit()

    client.get("/games/10/details")

    assert steam["details_calls"] == 1


def test_when_steam_is_down_an_old_copy_is_served_and_no_copy_is_a_503(client, steam, db):
    steam["error"] = SteamUnavailableError("down")
    assert client.get("/games/10/details").json() == {"detail": "steam_unavailable"}
    assert client.get("/games/10/details").status_code == 503

    steam["error"] = None
    client.get("/games/10/details")
    row = db.get(GameDetails, 10)
    assert row is not None
    row.fetched_at = datetime.datetime(2020, 1, 1)
    db.commit()
    steam["error"] = SteamUnavailableError("down")

    old = client.get("/games/10/details")

    assert old.status_code == 200 and old.json()["description"] == "Crowbar time."


def test_an_app_the_store_does_not_know_is_a_404_with_its_own_code(client, steam):
    steam["details"] = None

    response = client.get("/games/10/details")

    assert response.status_code == 404 and response.json() == {"detail": "no_details"}


def test_a_wishlist_game_has_a_card_too(client, steam):
    steam["details"] = DETAILS._replace(appid=30)

    assert client.get("/games/30/details").status_code == 200


@pytest.mark.parametrize("appid", [99, 12345])
def test_a_game_the_person_does_not_have_is_a_404_and_nothing_is_fetched(client, steam, appid):
    response = client.get(f"/games/{appid}/details")

    assert response.status_code == 404 and response.json() == {"detail": "not_found"}
    assert steam["details_calls"] == 0


def test_a_hidden_library_game_still_has_a_card(client, steam, db):
    crud.set_hidden(db, ME, [10], True)

    assert client.get("/games/10/details").status_code == 200


def test_someone_not_signed_in_is_a_401(db, steam):
    app.dependency_overrides[get_db] = lambda: db
    try:
        assert TestClient(app).get("/games/10/details").status_code == 401
    finally:
        app.dependency_overrides.clear()
    assert steam["details_calls"] == 0


def test_a_missing_protondb_answer_is_null_not_an_error(client, steam):
    steam["tier"] = None

    assert client.get("/games/10/details").json()["protondb"] is None


def test_an_unknown_deck_number_and_a_missing_one_are_told_apart(client, steam, db):
    steam["details"] = DETAILS._replace(deck_category=None)
    assert client.get("/games/10/details").json()["deck"] is None
    db.get(GameDetails, 10).fetched_at = datetime.datetime(2020, 1, 1)  # type: ignore[union-attr]
    db.commit()
    steam["details"] = DETAILS._replace(deck_category=0)

    assert client.get("/games/10/details").json()["deck"] == "unknown"


def test_tag_names_are_asked_once_and_stored_and_a_failed_ask_does_not_break_the_card(client, steam, db):
    steam["tags_error"] = SteamUnavailableError("tags down")

    body = client.get("/games/10/details").json()

    assert body["tags"] == [] and steam["tag_calls"] == 1  # the card opens, with no tag names yet
    steam["tags_error"] = None
    again = client.get("/games/10/details").json()  # a failure is retried at the next card, not after a day
    assert again["tags"] == ["Action", "Co-op"] and steam["tag_calls"] == 2
    assert {t.tagid: t.name for t in db.scalars(select(SteamTag))} == {19: "Action", 1685: "Co-op"}
    client.get("/games/10/details")
    assert steam["tag_calls"] == 2


def test_a_tag_id_nobody_names_does_not_make_every_card_ask_again(client, steam):
    steam["details"] = DETAILS._replace(tag_ids=(19, 424242))

    first = client.get("/games/10/details").json()
    client.get("/games/10/details")

    assert first["tags"] == ["Action"] and steam["tag_calls"] == 1


def test_tag_names_that_are_all_known_are_never_asked_for_again_even_after_a_day(client, steam, monkeypatch):
    client.get("/games/10/details")
    monkeypatch.setattr(game_details, "_tags_asked_at", datetime.datetime(2020, 1, 1))

    client.get("/games/10/details")

    assert steam["tag_calls"] == 1


def test_a_missing_name_is_asked_again_once_a_day_has_passed(client, steam, monkeypatch):
    steam["details"] = DETAILS._replace(tag_ids=(19, 424242))
    client.get("/games/10/details")
    monkeypatch.setattr(game_details, "_tags_asked_at", datetime.datetime(2020, 1, 1))

    client.get("/games/10/details")

    assert steam["tag_calls"] == 2


NOTHING_KNOWN = {"developers": [], "publishers": [], "reviews": None, "players": None, "metacritic": None, "metacritic_url": None, "dlc_count": 0, "dlc": [], "dlc_of": None, "dlc_of_appid": None, "pegi": None}
# What steam.client.parse_store_page gives (a fresh dict each time: the router swaps `dlc_ids` for the names), and what the card is then sent.
PAGE = {"metacritic": 96, "metacritic_url": "https://www.metacritic.com/game/pc/x", "dlc_count": 2, "dlc_ids": [501, 502], "dlc_of": None, "dlc_of_appid": None, "pegi": "16"}
SENT = {"metacritic": 96, "metacritic_url": "https://www.metacritic.com/game/pc/x", "dlc_count": 2, "dlc": [{"appid": 501, "name": "Expansion One", "image": game_details.SCREENSHOT_BASE + "steam/apps/501/abc123/header.jpg"}, {"appid": 502, "name": "Soundtrack", "image": None}], "dlc_of": None, "dlc_of_appid": None, "pegi": "16"}
REVIEWS = {"label": "Overwhelmingly Positive", "count": 900, "percent": 97}


def test_the_facts_under_the_title_are_stored_and_sent(client, steam):
    players = {"single": True, "multi": False}
    steam["details"] = DETAILS._replace(developers=("Valve",), publishers=("Valve", "Sierra"), reviews=REVIEWS, players=players)
    steam["page"] = dict(PAGE)

    first, second = client.get("/games/10/details").json(), client.get("/games/10/details").json()

    assert first["info"] == second["info"] == {"developers": ["Valve"], "publishers": ["Valve", "Sierra"], "reviews": REVIEWS, "players": players, **SENT}
    assert steam["page_calls"] == 1 and steam["dlc_calls"] == [[501, 502]]  # a fresh row asks nobody, and the names cost one call


def test_a_game_with_nothing_to_say_gets_empty_facts_not_missing_ones(client, steam):
    assert client.get("/games/10/details").json()["info"] == NOTHING_KNOWN


def test_a_store_website_that_does_not_answer_leaves_what_it_said_last_time(client, steam, db):
    steam["page"] = dict(PAGE)
    client.get("/games/10/details")
    db.get(GameDetails, 10).fetched_at = datetime.datetime(2000, 1, 1)
    db.commit()
    steam["page"] = None
    steam["details"] = DETAILS._replace(developers=("Renamed",))

    info = client.get("/games/10/details").json()["info"]

    assert steam["page_calls"] == 2 and info["developers"] == ["Renamed"]  # GetItems' part is replaced
    assert info["metacritic"] == 96 and info["pegi"] == "16"  # the website's part is kept


def test_a_row_from_before_the_facts_reads_as_nothing_known(client, steam, db):
    """The migration leaves old rows NULL; if Steam is down they are served as they are."""
    client.get("/games/10/details")
    row = db.get(GameDetails, 10)
    row.info, row.fetched_at = None, datetime.datetime(2000, 1, 1)
    db.commit()
    steam["error"] = SteamUnavailableError("down")

    response = client.get("/games/10/details")

    assert response.status_code == 200 and response.json()["info"] == NOTHING_KNOWN



def test_an_add_that_steam_does_not_name_is_left_out_of_the_list_but_counted(client, steam):
    steam["page"] = dict(PAGE)
    steam["dlc_names"] = {502: "Soundtrack"}

    info = client.get("/games/10/details").json()["info"]

    assert info["dlc_count"] == 2 and info["dlc"] == [{"appid": 502, "name": "Soundtrack", "image": None}]


def test_when_the_names_cannot_be_had_the_card_opens_without_them_and_asks_again_next_time(client, steam):
    steam["page"] = dict(PAGE)
    steam["dlc_error"] = SteamUnavailableError("down")
    first = client.get("/games/10/details").json()["info"]
    steam["dlc_error"] = None
    steam["page"] = dict(PAGE)
    second = client.get("/games/10/details").json()["info"]

    assert first["dlc_count"] == 2 and first["dlc"] == []  # the count still shows, plain
    assert steam["page_calls"] == 2 and second["dlc"] == SENT["dlc"]  # a row without names is not "fresh"


def test_a_game_without_add_ons_asks_for_no_names(client, steam):
    steam["page"] = {"metacritic": None, "metacritic_url": None, "dlc_count": 0, "dlc_ids": [], "dlc_of": None, "dlc_of_appid": None, "pegi": None}
    client.get("/games/10/details")

    assert steam["dlc_calls"] == []


def test_an_add_on_sends_its_base_game_and_its_id(client, steam):
    steam["page"] = {"metacritic": None, "metacritic_url": None, "dlc_count": 0, "dlc_ids": [], "dlc_of": "Half-Life", "dlc_of_appid": 70, "pegi": None}

    info = client.get("/games/10/details").json()["info"]

    assert info["dlc_of"] == "Half-Life" and info["dlc_of_appid"] == 70


def test_a_row_saved_before_the_list_existed_is_refreshed_at_its_next_opening(client, steam, db):
    """Counted add-ons without names, or a base game without its id, are the old shape: waiting a week would leave the pop-up dead for games already seen."""
    steam["page"] = dict(PAGE)
    client.get("/games/10/details")
    row = db.get(GameDetails, 10)
    row.info = {**row.info, "page": {"metacritic": 96, "dlc_count": 2, "dlc_of": None, "pegi": "16"}}
    db.commit()
    steam["page"] = dict(PAGE)

    info = client.get("/games/10/details").json()["info"]

    assert steam["page_calls"] == 2 and info["dlc"] == SENT["dlc"]


def test_a_row_with_a_score_but_no_saved_link_to_metacritic_is_refreshed_once(client, steam, db):
    """Rows saved before the card linked to Metacritic have the score and no `metacritic_url` key; a row that has the key (even as None) is not asked again."""
    steam["page"] = dict(PAGE)
    client.get("/games/10/details")
    row = db.get(GameDetails, 10)
    old = {key: value for key, value in row.info["page"].items() if key != "metacritic_url"}
    row.info = {**row.info, "page": old}
    db.commit()
    steam["page"] = dict(PAGE)

    info = client.get("/games/10/details").json()["info"]
    client.get("/games/10/details")

    assert steam["page_calls"] == 2 and info["metacritic_url"] == PAGE["metacritic_url"]


def test_a_game_with_a_score_but_no_link_is_not_asked_again(client, steam):
    steam["page"] = {**PAGE, "metacritic_url": None}
    client.get("/games/10/details")

    info = client.get("/games/10/details").json()["info"]

    assert steam["page_calls"] == 1 and info["metacritic"] == 96 and info["metacritic_url"] is None


def test_a_row_whose_lines_were_saved_without_a_cover_key_is_refreshed(client, steam, db):
    steam["page"] = dict(PAGE)
    client.get("/games/10/details")
    row = db.get(GameDetails, 10)
    page = {**row.info["page"], "dlc": [{"appid": 501, "name": "Expansion One"}]}
    row.info = {**row.info, "page": page}
    db.commit()
    steam["page"] = dict(PAGE)

    info = client.get("/games/10/details").json()["info"]

    assert steam["page_calls"] == 2 and info["dlc"] == SENT["dlc"]