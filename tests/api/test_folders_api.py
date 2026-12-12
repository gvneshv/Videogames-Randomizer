"""The folder endpoints over HTTP: who may call them, what each answers, and that nobody reaches someone else's folder."""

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

ME = "76561198000000001"
OTHER = "76561198000000002"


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
    for steamid in (ME, OTHER):
        crud.get_or_create_user(db, steamid)
        crud.upsert_owned_games(db, steamid, [SteamGame(appid=n, name=f"Game {n}") for n in (10, 20, 30)])
    app.dependency_overrides[get_db] = lambda: db
    c = TestClient(app, follow_redirects=False)
    login_as(c, ME)
    yield c
    app.dependency_overrides.clear()


def create(client, name="Co-op"):
    response = client.post("/folders", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


# ---- login -----------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("get", "/folders", None),
        ("post", "/folders", {"name": "x"}),
        ("post", "/folders/1/rename", {"name": "x"}),
        ("post", "/folders/1/delete", None),
        ("get", "/folders/1/games", None),
        ("get", "/games/10/folders", None),
        ("get", "/games/in-folders", None),
        ("post", "/folders/1/games", {"add": [10]}),
    ],
)
def test_every_endpoint_requires_login(db, method, path, body):
    app.dependency_overrides[get_db] = lambda: db
    try:
        response = getattr(TestClient(app), method)(path, **({"json": body} if body is not None else {}))
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 401


# ---- making, renaming, deleting ------------------------------------------------------------------------------------------------------


def test_a_folder_is_created_listed_renamed_and_deleted(client):
    folder_id = create(client, "  Co-op  ")

    assert client.get("/folders").json() == {"folders": [{"id": folder_id, "name": "Co-op", "count": 0}], "max": settings.max_folders_per_user}
    assert client.post(f"/folders/{folder_id}/rename", json={"name": "Local co-op"}).json() == {"id": folder_id, "name": "Local co-op"}
    assert client.post(f"/folders/{folder_id}/delete").json() == {"deleted": True}
    assert client.get("/folders").json()["folders"] == []


@pytest.mark.parametrize(
    ("name", "status", "code"),
    [("", 422, "name_empty"), ("   ", 422, "name_empty"), ("x" * 41, 422, "name_too_long"), ("bad\x00", 422, "name_invalid")],
)
def test_a_bad_name_is_refused_with_its_code(client, name, status, code):
    response = client.post("/folders", json={"name": name})

    assert (response.status_code, response.json()["detail"]) == (status, code)


def test_a_repeated_name_is_a_conflict(client):
    create(client, "Co-op")

    response = client.post("/folders", json={"name": "CO-OP"})

    assert (response.status_code, response.json()["detail"]) == (409, "name_taken")


def test_the_cap_is_a_conflict(client, monkeypatch):
    monkeypatch.setattr(settings, "max_folders_per_user", 2)
    create(client, "A")
    create(client, "B")

    response = client.post("/folders", json={"name": "C"})

    assert (response.status_code, response.json()["detail"]) == (409, "limit_reached")


def test_a_body_without_a_name_is_refused_by_validation(client):
    assert client.post("/folders", json={}).status_code == 422


# ---- games in folders ----------------------------------------------------------------------------------------------------------------


def test_games_are_added_listed_counted_and_removed(client):
    folder_id = create(client)

    assert client.post(f"/folders/{folder_id}/games", json={"add": [20, 10]}).json() == {"added": 2, "removed": 0}
    assert client.get(f"/folders/{folder_id}/games").json() == {"games": [{"appid": 10, "name": "Game 10"}, {"appid": 20, "name": "Game 20"}]}
    assert client.get("/folders").json()["folders"][0]["count"] == 2
    assert client.post(f"/folders/{folder_id}/games", json={"remove": [10]}).json() == {"added": 0, "removed": 1}
    assert [game["appid"] for game in client.get(f"/folders/{folder_id}/games").json()["games"]] == [20]


def test_a_game_says_which_of_my_folders_hold_it(client, db):
    first = create(client, "Co-op")
    second = create(client, "Short")
    create(client, "Empty")
    client.post(f"/folders/{first}/games", json={"add": [10, 20]})
    client.post(f"/folders/{second}/games", json={"add": [20]})
    # Another person's folder with the same game in it never shows up in my answer.
    crud.set_folder_members(db, OTHER, crud.create_folder(db, OTHER, "Theirs", max_folders=5).id, [10], True)

    assert client.get("/games/10/folders").json() == {"folder_ids": [first]}
    assert client.get("/games/20/folders").json() == {"folder_ids": [first, second]}
    assert client.get("/games/30/folders").json() == {"folder_ids": []}


def test_a_game_the_person_does_not_own_is_in_no_folder_as_far_as_they_can_tell(client):
    create(client)

    assert client.get("/games/999/folders").json() == {"folder_ids": []}


def test_a_hidden_game_still_names_its_folders(client, db):
    folder_id = create(client)
    client.post(f"/folders/{folder_id}/games", json={"add": [10]})
    crud.set_hidden(db, ME, [10], True)

    assert client.get("/games/10/folders").json() == {"folder_ids": [folder_id]}


def test_a_game_in_both_lists_is_taken_out(client):
    folder_id = create(client)
    client.post(f"/folders/{folder_id}/games", json={"add": [10]})

    result = client.post(f"/folders/{folder_id}/games", json={"add": [10, 20], "remove": [10]}).json()

    assert result == {"added": 1, "removed": 1}
    assert [game["appid"] for game in client.get(f"/folders/{folder_id}/games").json()["games"]] == [20]


def test_hiding_a_game_leaves_it_in_its_folder_out_of_sight_until_it_is_unhidden(client):
    folder_id = create(client)
    client.post(f"/folders/{folder_id}/games", json={"add": [10, 20]})

    client.post("/games/hidden", json={"hide": [10]})
    hidden_view = client.get(f"/folders/{folder_id}/games").json()["games"]
    assert [game["appid"] for game in hidden_view] == [20]
    assert client.get("/folders").json()["folders"][0]["count"] == 1

    client.post("/games/hidden", json={"unhide": [10]})
    assert [game["appid"] for game in client.get(f"/folders/{folder_id}/games").json()["games"]] == [10, 20]
    assert client.get("/folders").json()["folders"][0]["count"] == 2


def test_a_game_the_person_does_not_own_is_ignored(client):
    folder_id = create(client)

    assert client.post(f"/folders/{folder_id}/games", json={"add": [99999]}).json() == {"added": 0, "removed": 0}


# ---- somebody else's folder ----------------------------------------------------------------------------------------------------------


def test_someone_elses_folder_looks_exactly_like_one_that_does_not_exist(client, db):
    theirs = crud.create_folder(db, OTHER, "Theirs", max_folders=20).id
    crud.set_folder_members(db, OTHER, theirs, [10], True)

    answers = [
        client.get(f"/folders/{theirs}/games"),
        client.post(f"/folders/{theirs}/games", json={"add": [20]}),
        client.post(f"/folders/{theirs}/rename", json={"name": "Mine"}),
        client.post(f"/folders/{theirs}/delete"),
        client.get("/folders/99999/games"),
        client.post("/folders/99999/delete"),
    ]

    assert [(r.status_code, r.json()["detail"]) for r in answers] == [(404, "not_found")] * 6
    assert client.get("/folders").json()["folders"] == []  # not in my list either
    assert [g.name for g in crud.get_folder_games(db, OTHER, theirs) or []] == ["Game 10"]  # and nothing of theirs changed
    assert crud.get_folders(db, OTHER)[0].name == "Theirs"


def test_a_folder_id_that_is_not_a_number_is_refused_by_validation(client):
    assert client.get("/folders/abc/games").status_code == 422


def test_the_folder_endpoints_have_a_rate_limit(client):
    for _ in range(30):
        assert client.get("/folders").status_code == 200

    assert client.get("/folders").status_code == 429


def test_the_games_in_folders_lists_each_appid_once_and_only_the_persons_own(client, db):
    first, second = create(client, "A"), create(client, "B")
    client.post(f"/folders/{first}/games", json={"add": [10, 20]})
    client.post(f"/folders/{second}/games", json={"add": [20]})
    other = crud.create_folder(db, OTHER, "Theirs", max_folders=20)
    crud.set_folder_members(db, OTHER, other.id, [30], True)

    response = client.get("/games/in-folders")

    assert response.status_code == 200
    assert response.json() == {"appids": [10, 20]}  # 20 is in two folders and still listed once; 30 is in somebody else's folder


def test_the_games_in_folders_is_empty_without_folders_and_follows_removal(client):
    assert client.get("/games/in-folders").json() == {"appids": []}
    folder = create(client)
    client.post(f"/folders/{folder}/games", json={"add": [10]})
    assert client.get("/games/in-folders").json() == {"appids": [10]}
    client.post(f"/folders/{folder}/delete")
    assert client.get("/games/in-folders").json() == {"appids": []}
