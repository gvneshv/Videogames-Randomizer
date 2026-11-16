"""Every `app.db.crud` function that writes must commit for itself.

`run_db` (app/db/session.py) closes the session after each call so a request never holds a connection while it waits.
`close()` rolls back whatever is uncommitted, so a writer that relied on the caller to commit would silently lose its data.
These tests pin the contract from two sides: a structural guard that catches a NEW writer which forgets,
and behaviour checks that data written through `run_db` is there for a different session afterwards.
"""

import ast
import datetime
import inspect

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import crud
from app.db.models import User
from app.db.session import Base, run_db

#: Calls that put a change into the session. A function that makes any of them must also commit.
WRITING_CALLS = {"add", "add_all", "delete", "merge", "insert", "update", "on_conflict_do_nothing", "on_conflict_do_update"}


def _public_functions():
    tree = ast.parse(inspect.getsource(crud))
    return [node for node in tree.body if isinstance(node, ast.FunctionDef) and not node.name.startswith("_")]


def _called_names(function: ast.FunctionDef) -> set[str]:
    names = set()
    for node in ast.walk(function):
        if isinstance(node, ast.Call):
            target = node.func
            names.add(target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", ""))
    return names


def test_the_guard_looks_at_real_functions():
    """If the module is reorganised so this finds nothing, the guard below would pass for the wrong reason."""
    names = {f.name for f in _public_functions()}
    assert {"ensure_account_id", "upsert_owned_games", "set_included", "delete_user"} <= names


@pytest.mark.parametrize("function", _public_functions(), ids=lambda f: f.name)
def test_a_crud_function_that_writes_also_commits(function):
    called = _called_names(function)
    if called & WRITING_CALLS:
        assert "commit" in called or called & {"get_or_create_user", "ensure_account_id", "claim_sync"}, (
            f"crud.{function.name} writes but never commits: `run_db` closes the session afterwards and the change would be rolled back"
        )


@pytest.fixture
def factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'commits.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine)
    engine.dispose()


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
async def test_writes_made_through_run_db_survive_the_close(factory, anyio_backend):
    steamid = "76561198000000001"

    await run_db(crud.get_or_create_user, factory(), steamid)
    await run_db(crud.set_persona_name, factory(), steamid, "Ada")
    issued = await run_db(crud.ensure_account_id, factory(), steamid)
    sign_in = await run_db(crud.create_session, factory(), steamid, "Firefox on Linux", datetime.timedelta(days=30))

    with factory() as other:
        user = other.get(User, steamid)
        assert user is not None
        assert user.persona_name == "Ada"
        assert issued is not None and crud.get_account_id(other, steamid) == issued
        assert [row.id for row in crud.list_sessions(other, steamid)] == [sign_in]