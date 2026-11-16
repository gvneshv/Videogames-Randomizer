"""Account IDs: the format, the encryption, and the database functions around them (app/account/account_id.py, crud.*account_id*)."""

import pytest
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.account import account_id
from app.config import settings
from app.db import crud
from app.db.models import User
from app.db.session import Base

ALPHABET = set("ABCDEFGHJKLMNPQRSTUVWXYZ23456789")


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


# ---- the ID itself --------------------------------------------------------------------------------------------------------------------


def test_a_new_id_has_four_groups_of_five_from_the_unambiguous_alphabet():
    value = account_id.new_account_id()
    groups = value.split("-")
    assert [len(g) for g in groups] == [5, 5, 5, 5]
    assert set("".join(groups)) <= ALPHABET


def test_new_ids_do_not_repeat():
    assert len({account_id.new_account_id() for _ in range(500)}) == 500


@pytest.mark.parametrize("typed", ["K7M2P-XQ4RT-9HWNB-3DFZC", "k7m2p-xq4rt-9hwnb-3dfzc", " K7M2P XQ4RT 9HWNB 3DFZC ", "K7M2PXQ4RT9HWNB3DFZC", "k7m2p\txq4rt-9hwnb\n3dfzc"])
def test_what_a_person_types_is_accepted_in_any_case_and_spacing(typed):
    assert account_id.matches("K7M2P-XQ4RT-9HWNB-3DFZC", typed)


@pytest.mark.parametrize("typed", ["", "K7M2P-XQ4RT-9HWNB-3DFZD", "K7M2P-XQ4RT-9HWNB", "K7M2P-XQ4RT-9HWNB-3DFZC-A", "76561198000000000"])
def test_anything_else_is_rejected(typed):
    assert not account_id.matches("K7M2P-XQ4RT-9HWNB-3DFZC", typed)


# ---- encryption -----------------------------------------------------------------------------------------------------------------------


def test_the_stored_form_is_not_the_id_and_decrypts_back():
    value = account_id.new_account_id()
    token = account_id.encrypt(value)
    assert value not in token and value.replace("-", "") not in token
    assert account_id.decrypt(token) == value


def test_encrypting_twice_gives_different_tokens():
    """Why the database cannot be searched for an ID, and why lookups decrypt: Fernet is randomized."""
    value = account_id.new_account_id()
    assert account_id.encrypt(value) != account_id.encrypt(value)


def test_another_key_cannot_read_a_token(monkeypatch):
    token = account_id.encrypt("K7M2P-XQ4RT-9HWNB-3DFZC")
    monkeypatch.setattr(settings, "user_id_encryption_key", Fernet.generate_key().decode())
    with pytest.raises(InvalidToken):
        account_id.decrypt(token)


def test_the_cookie_secret_is_not_the_encryption_key():
    assert settings.user_id_encryption_key != settings.session_secret_key


# ---- ensure_account_id / get_account_id ------------------------------------------------------------------------------------------------


def test_a_user_gets_an_id_once_and_keeps_it(db):
    crud.get_or_create_user(db, "1")
    assert crud.get_account_id(db, "1") is None

    crud.ensure_account_id(db, "1")
    first = crud.get_account_id(db, "1")
    crud.ensure_account_id(db, "1")
    crud.ensure_account_id(db, "1")

    assert first is not None and len(first.replace("-", "")) == 20
    assert crud.get_account_id(db, "1") == first


def test_the_database_holds_only_the_encrypted_form(db):
    crud.get_or_create_user(db, "1")
    crud.ensure_account_id(db, "1")
    readable = crud.get_account_id(db, "1")
    assert readable is not None

    stored = db.execute(text("SELECT account_id_encrypted FROM users")).scalar_one()

    assert stored != readable and readable.replace("-", "") not in stored
    assert account_id.decrypt(stored) == readable


def test_users_get_different_ids(db):
    for steamid in ("1", "2", "3"):
        crud.get_or_create_user(db, steamid)
        crud.ensure_account_id(db, steamid)
    assert len({crud.get_account_id(db, s) for s in ("1", "2", "3")}) == 3


def test_ensure_never_creates_a_user(db):
    crud.ensure_account_id(db, "nobody")
    assert db.scalar(select(User).where(User.steamid == "nobody")) is None
    assert crud.get_account_id(db, "nobody") is None


def test_a_second_sign_in_racing_the_first_cannot_replace_the_id(db, monkeypatch):
    """Both requests saw NULL; the loser's UPDATE must match nothing instead of overwriting the winner's ID."""
    crud.get_or_create_user(db, "1")
    crud.ensure_account_id(db, "1")
    winner = crud.get_account_id(db, "1")
    # The SELECT that normally short-circuits is made to report "still NULL", as it would to the request that lost the race.
    monkeypatch.setattr(db, "scalar", lambda *a, **k: None)

    crud.ensure_account_id(db, "1")

    monkeypatch.undo()
    assert crud.get_account_id(db, "1") == winner


# ---- find_steamid_by_account_id --------------------------------------------------------------------------------------------------------


def _users_with_ids(db, *steamids) -> dict[str, str]:
    ids = {}
    for steamid in steamids:
        crud.get_or_create_user(db, steamid)
        crud.ensure_account_id(db, steamid)
        issued = crud.get_account_id(db, steamid)
        assert issued is not None
        ids[steamid] = issued
    return ids


def test_the_right_user_is_found_by_their_id(db):
    ids = _users_with_ids(db, "1", "2", "3")
    assert crud.find_steamid_by_account_id(db, ids["2"]) == "2"
    assert crud.find_steamid_by_account_id(db, ids["3"]) == "3"


def test_sloppy_typing_still_finds_the_user(db):
    ids = _users_with_ids(db, "1")
    assert crud.find_steamid_by_account_id(db, ids["1"].lower().replace("-", " ")) == "1"


def test_an_unknown_id_finds_nobody(db):
    _users_with_ids(db, "1")
    assert crud.find_steamid_by_account_id(db, "AAAAA-AAAAA-AAAAA-AAAAA") is None


def test_a_steamid_is_not_an_account_id(db):
    """The whole point: the public identifier must not work as the secret."""
    _users_with_ids(db, "76561198000000000")
    assert crud.find_steamid_by_account_id(db, "76561198000000000") is None


def test_users_without_an_id_are_skipped(db):
    crud.get_or_create_user(db, "old-user")
    ids = _users_with_ids(db, "1")
    assert crud.find_steamid_by_account_id(db, ids["1"]) == "1"


def test_an_unreadable_token_is_an_error_not_a_miss(db, monkeypatch):
    ids = _users_with_ids(db, "1")
    monkeypatch.setattr(settings, "user_id_encryption_key", Fernet.generate_key().decode())
    with pytest.raises(InvalidToken):
        crud.find_steamid_by_account_id(db, ids["1"])
