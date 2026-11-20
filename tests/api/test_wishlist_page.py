"""The wishlist panel on the index page: what the server renders, and that the script's texts and the server's answers stay in step.

The behaviour of wishlist.js itself (clicks, dialogs, the reload after "Bought") is checked in a real browser, not here;
what is pinned here is everything a browser check cannot cheaply keep pinned:
the markup, the escaping, the empty states, and the lists of codes and strings that must match.
"""

import datetime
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
from app.routers.common import format_usd
from app.steam.client import Game as SteamGame
from app.steam.client import StoreItem, WishlistEntry


def _open_tag(html: str, tag: str, element_id: str) -> str:
    """The opening tag of ``<tag id="element_id" ...>``, so a test can look at its attributes (``hidden``, ``data-*``) and not at the page around it.

    Fails with a readable message when the element is missing: ``None.group`` would hide which element the page lost.
    """
    found = re.search(rf'<{tag} id="{re.escape(element_id)}"[^>]*>', html)
    assert found, f"no <{tag} id={element_id!r}> on the page"
    return found.group(0)

ME = "76561198000000001"
OTHER = "76561198000000002"
BROWSER = {"accept": "text/html,application/xhtml+xml"}
ROOT = Path(__file__).resolve().parents[2]
WISHLIST_JS = (ROOT / "app" / "static" / "js" / "wishlist.js").read_text(encoding="utf-8")
INDEX = (ROOT / "app" / "templates" / "index.html").read_text(encoding="utf-8")
ROUTER = (ROOT / "app" / "routers" / "wishlist.py").read_text(encoding="utf-8")


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    for steamid in (ME, OTHER):
        crud.get_or_create_user(session, steamid)
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client(db, login_as):
    app.dependency_overrides[get_db] = lambda: db
    c = TestClient(app)
    login_as(c, ME)
    yield c
    app.dependency_overrides.clear()


def add_wishlist(db, games, steamid=ME):
    """games: (appid, name, price_cents); added on consecutive days."""
    entries = [WishlistEntry(appid, 0, datetime.datetime(2026, 1, 1) + datetime.timedelta(days=appid)) for appid, _, _ in games]
    items = [StoreItem(appid, name, cents) for appid, name, cents in games]
    crud.claim_wishlist_fetch(db, steamid, 0)
    crud.sync_wishlist(db, steamid, entries, items, cap=1000)


def page(client) -> str:
    return client.get("/", headers=BROWSER).text


def panel(html: str) -> str:
    return html.split('id="wishlist-panel"')[1].split("</aside>")[0]


# ---- the panel and the layout -------------------------------------------------------------------------------------------------------


def test_a_signed_in_page_has_the_panel_the_two_buttons_the_dialog_and_the_script(client):
    html = page(client)

    assert 'id="wishlist-panel"' in html and 'id="wishlist-fetch"' in html and 'id="wishlist-pick"' in html
    assert "Fetch wishlist" in html and "Next I&rsquo;m buying" in html
    assert '<dialog id="wishlist-dialog"' in html and "data-auto-open" not in html.split('id="wishlist-dialog"')[1].split(">")[0]
    assert '<script src="/static/js/wishlist.js" defer></script>' in html


def test_the_two_buttons_are_in_the_main_panel_and_the_wishlist_is_its_own_panel_after_it(client):
    html = page(client)

    main = html.split('<main class="panel main-panel">')[1].split("</main>")[0]
    assert 'id="wishlist-fetch"' in main and 'id="wishlist-pick"' in main and 'id="wishlist-panel"' not in main
    assert html.index("</main>") < html.index('id="wishlist-panel"')  # library | main | wishlist, in this order in the markup (the stacked layout follows it)


def test_a_visitor_who_is_not_signed_in_sees_no_wishlist_at_all(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        html = TestClient(app).get("/", headers=BROWSER).text
    finally:
        app.dependency_overrides.clear()

    assert "wishlist" not in html.lower()


def test_the_layout_classes_follow_who_is_looking_and_whether_there_is_a_library(client, db):
    html = page(client)
    assert 'class="workspace has-wishlist"' in html and 'class="shell with-wishlist"' in html  # signed in, nothing fetched yet

    crud.upsert_owned_games(db, ME, [SteamGame(appid=10, name="Owned")])
    html = page(client)
    assert 'class="workspace has-library has-wishlist"' in html


# ---- what the server renders -----------------------------------------------------------------------------------------------------------


def test_before_the_first_fetch_the_panel_invites_one_and_has_no_list(client):
    html = panel(page(client))

    assert "hidden" not in _open_tag(html, "p", "wishlist-never")
    assert "hidden" in _open_tag(html, "p", "wishlist-none")
    assert "hidden" in _open_tag(html, "ul", "wishlist")
    assert '<span id="wishlist-count" class="selected-count"></span>' in html


def test_a_wishlist_fetched_empty_says_it_is_empty_not_that_it_was_never_fetched(client, db):
    crud.claim_wishlist_fetch(db, ME, 0)

    html = panel(page(client))

    assert "hidden" in _open_tag(html, "p", "wishlist-never")
    assert "hidden" not in _open_tag(html, "p", "wishlist-none")


def test_the_rows_are_alphabetical_with_ticks_prices_and_a_bought_button_each(client, db):
    add_wishlist(db, [(3, "banana", 500), (1, "Apple", None), (2, "Cherry", 1999)])
    crud.set_wishlist_ticks(db, ME, [2], False)

    html = panel(page(client))

    rows = re.findall(r'<li data-appid="(\d+)">(.*?)</li>', html, flags=re.S)
    assert [appid for appid, _ in rows] == ["1", "3", "2"]  # Apple, banana, Cherry
    by_appid = dict(rows)
    assert "checked" in by_appid["1"] and "checked" in by_appid["3"] and "checked" not in by_appid["2"]
    assert '<span class="wishlist-price">$5.00</span>' in by_appid["3"] and '<span class="wishlist-price">$19.99</span>' in by_appid["2"]
    assert "wishlist-price" not in by_appid["1"]  # no price known: nothing is drawn
    for appid, row in rows:
        assert f'data-bought-appid="{appid}"' in row and 'class="row-bought"' in row
    assert '<span id="wishlist-count" class="selected-count">3 on your wishlist, 2 ticked</span>' in html
    assert "hidden" not in _open_tag(html, "ul", "wishlist")
    assert all("hidden" in _open_tag(html, "p", f"wishlist-{n}") for n in ("never", "none"))


def test_a_name_is_text_never_markup(client, db):
    add_wishlist(db, [(1, "<script>alert(1)</script>", None), (2, '"><img src=x onerror=alert(2)>', None)])

    html = page(client)

    assert "<script>alert(1)</script>" not in html and "<img src=x" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_nobody_sees_anothers_wishlist_on_their_page(client, db):
    add_wishlist(db, [(7, "Secret Game", 100)], steamid=OTHER)

    assert "Secret Game" not in page(client) and "$1.00" not in page(client)


def test_the_randomize_error_page_carries_the_panel_too(client, db):
    """"Nothing to pick from" renders the same index page behind its dialog, so the wishlist must be there."""
    add_wishlist(db, [(1, "Wanted", None)])

    html = client.post("/randomize", headers=BROWSER).text

    assert 'id="wishlist-panel"' in html and "Wanted" in panel(html)


# ---- the page is cached nowhere it should not be, and nothing inline ------------------------------------------------------------------


def test_the_panel_adds_no_inline_script_style_or_handler(client, db):
    add_wishlist(db, [(1, "Wanted", 100)])
    html = panel(page(client))

    assert "<script" not in html and "style=" not in html and not re.search(r"\son[a-z]+=", html)


def test_the_script_never_builds_markup_from_text(client):
    """A name is data from Steam: it may only ever be assigned as text."""
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert forbidden not in WISHLIST_JS


# ---- what must stay in step ----------------------------------------------------------------------------------------------------------


def kebab(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "-", name).lower()


def panel_attributes() -> set[str]:
    """The data-* attributes on the panel's own opening tag (the list inside it has a few of its own, read as `list.dataset`)."""
    opening = INDEX.split('id="wishlist-panel"')[1].split("<h2")[0]
    return set(re.findall(r"\bdata-([a-z-]+)=", opening))


def test_every_string_the_script_reads_is_in_the_template():
    """`text.fooBar` in wishlist.js is `data-foo-bar` on the panel; a missing one would show "undefined" to a person."""
    used = set(re.findall(r"\btext\.(\w+)", WISHLIST_JS))
    assert used, "the script reads no texts?"
    attributes = panel_attributes()
    missing = sorted(name for name in used if kebab(name) not in attributes)
    assert missing == [], f"wishlist.js reads texts the template does not have: {missing}"


def test_every_string_the_template_offers_is_used_by_the_script():
    attributes = panel_attributes()
    used = {kebab(name) for name in re.findall(r"\btext\.(\w+)", WISHLIST_JS)}
    assert sorted(attributes - used) == [], "the template carries texts nothing reads"


def test_every_code_the_router_can_answer_with_is_handled_by_the_script():
    """The codes (`detail`) of routers/wishlist.py are the contract with wishlist.js; an unhandled one would fall into the generic error."""
    spoken = [quoted for expression in re.findall(r"detail=([^)\n]*)", ROUTER) for quoted in re.findall(r'"([a-z_]+)"', expression)]
    codes = set(spoken) | {"cooldown"}  # the cooldown answer is built by _cooldown() as a dict, not with detail=
    assert codes == {"busy", "steam_unavailable", "wishlist_unreadable", "none_ticked", "wishlist_empty", "not_found", "cooldown"}, "a code was added or removed: update wishlist.js"
    for code in codes:
        assert f'"{code}"' in WISHLIST_JS, f"wishlist.js does not handle {code}"


def test_the_row_the_script_builds_has_the_classes_and_attributes_the_template_row_has():
    macro = INDEX.split("{% macro wishlist_row(game) %}")[1].split("{% endmacro %}")[0]
    for token in ("wishlist-name", "wishlist-price", "row-bought", "data-bought-appid", "data-appid", "autocomplete"):
        assert token in macro, f"the template row lost {token}"
    for token in ("wishlist-name", "wishlist-price", "row-bought", "boughtAppid", "appid", "autocomplete"):
        assert token in WISHLIST_JS, f"the script's row lost {token}"


def test_the_cap_in_the_panel_is_the_one_the_code_enforces(client):
    assert settings.max_wishlist_per_user == 1000
    assert "{max}" in panel(page(client))  # the number is filled in from the server's answer, never typed into the text


# ---- price text -------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cents", "expected"),
    [(999, "$9.99"), (0, "$0.00"), (5, "$0.05"), (100, "$1.00"), (123456, "$1,234.56"), (None, None), (-1, None)],
)
def test_prices_are_formatted_in_one_place(cents, expected):
    assert format_usd(cents) == expected