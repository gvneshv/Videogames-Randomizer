"""The wishlist panel and the main panel's buttons on the index page: what the server renders, and that the script's texts and the server's answers stay in step.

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
    found = re.search(rf'<{tag}\b[^>]*\bid="{re.escape(element_id)}"[^>]*>', html)
    assert found, f"no <{tag} id={element_id!r}> on the page"
    return found.group(0)

ME = "76561198000000001"
OTHER = "76561198000000002"
BROWSER = {"accept": "text/html,application/xhtml+xml"}
ROOT = Path(__file__).resolve().parents[2]
WISHLIST_JS = (ROOT / "app" / "static" / "js" / "wishlist.js").read_text(encoding="utf-8")
INDEX = (ROOT / "app" / "templates" / "index.html").read_text(encoding="utf-8")
ROUTER = (ROOT / "app" / "routers" / "wishlist.py").read_text(encoding="utf-8")
PAGES_ROUTER = (ROOT / "app" / "routers" / "pages.py").read_text(encoding="utf-8")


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
    crud.sync_wishlist(db, steamid, entries, items, cap=1000)  # also stamps the wishlist as fetched


def page(client) -> str:
    return client.get("/", headers=BROWSER).text


def panel(html: str) -> str:
    return html.split('id="wishlist-panel"')[1].split("</aside>")[0]


# ---- the panel and the layout -------------------------------------------------------------------------------------------------------


def test_a_signed_in_page_has_the_panel_the_buttons_the_dialog_and_the_script(client):
    html = page(client)

    assert 'id="wishlist-panel"' in html and 'id="library-pick"' in html and 'id="wishlist-pick"' in html
    assert "Pick a game for me" in html and "Next I&rsquo;m buying" in html and "Fetch my games" in html
    assert "Fetch wishlist" not in html  # the one fetch button fetches both
    assert '<dialog id="action-dialog"' in html and "data-auto-open" not in html.split('id="action-dialog"')[1].split(">")[0]
    assert '<script src="/static/js/wishlist.js" defer></script>' in html


def test_the_buttons_are_in_the_main_panel_in_the_order_play_fetch_buy_then_the_account_buttons(client):
    html = page(client)

    main = html.split('<main class="panel main-panel">')[1].split("</main>")[0]
    assert 'id="wishlist-panel"' not in main
    positions = [main.index(marker) for marker in ('id="library-pick"', 'action="/games/refresh"', 'id="wishlist-pick"', 'href="/settings"', 'action="/logout"')]
    assert positions == sorted(positions)
    assert html.index("</main>") < html.index('id="wishlist-panel"')  # library | main | wishlist, in this order in the markup (the stacked layout follows it)


def test_fetching_is_a_plain_form_so_it_works_without_script_and_through_the_unapplied_ticks_guard(client):
    main = page(client).split('<main class="panel main-panel">')[1].split("</main>")[0]

    assert '<form action="/games/refresh" method="post" class="inline-form action-fetch">' in main


def test_the_dialogs_extra_buttons_start_hidden(client):
    dialog = page(client).split('<dialog id="action-dialog"')[1].split("</dialog>")[0]

    assert "hidden" in _open_tag(dialog, "button", "action-dialog-again") and "hidden" in _open_tag(dialog, "form", "action-dialog-fetch")
    assert '<form method="dialog"><button class="btn btn-primary">Got it</button></form>' in dialog
    assert 'action="/games/refresh"' in dialog  # nothing fetched yet: the dialog can offer the fetch itself


def test_a_visitor_who_is_not_signed_in_sees_no_wishlist_at_all(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        html = TestClient(app).get("/", headers=BROWSER).text
    finally:
        app.dependency_overrides.clear()

    # The landing page talks about the wishlist; what must be absent is the panel and its data.
    assert 'id="wishlist-panel"' not in html and 'id="wishlist"' not in html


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
    crud.sync_wishlist(db, ME, [], [], cap=1000)  # fetched, and Steam listed nothing

    html = panel(page(client))

    assert "hidden" in _open_tag(html, "p", "wishlist-never")
    assert "hidden" not in _open_tag(html, "p", "wishlist-none")


def test_the_rows_are_alphabetical_with_ticks_prices_and_a_bought_button_each(client, db):
    add_wishlist(db, [(3, "banana", 500), (1, "Apple", None), (2, "Cherry", 1999)])
    crud.set_wishlist_ticks(db, ME, [2], False)

    html = panel(page(client))

    rows = re.findall(r'<li data-appid="(\d+)"[^>]*>(.*?)</li>', html, flags=re.S)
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


def attributes_of(marker: str) -> set[str]:
    """The data-* attributes on the opening tag of the element with this `id="..."` (what follows ends at its first child: an <h2> or a <button>)."""
    opening = re.split(r"<h2|<button", INDEX.split(marker)[1])[0]
    return set(re.findall(r"\bdata-([a-z-]+)=", opening))


def panel_attributes() -> set[str]:
    """What the script reads as `text.*`: the main panel's strings (the pick buttons) and the wishlist panel's.
    The list inside the wishlist has a few of its own, read as `list.dataset`."""
    return attributes_of('id="main-actions"') | attributes_of('id="wishlist-panel"')


def test_the_two_panels_never_use_the_same_text_name():
    """The script merges both sets into one object: a name on both panels would silently let one hide the other."""
    assert attributes_of('id="main-actions"') & attributes_of('id="wishlist-panel"') == set()


def test_every_string_the_script_reads_is_in_the_template():
    """`text.fooBar` in wishlist.js is `data-foo-bar` on one of the two panels, a missing one would show "undefined" to a person."""
    used = set(re.findall(r"\btext\.(\w+)", WISHLIST_JS))
    assert used, "the script reads no texts?"
    attributes = panel_attributes()
    missing = sorted(name for name in used if kebab(name) not in attributes)
    assert missing == [], f"wishlist.js reads texts the template does not have: {missing}"


def test_every_string_the_template_offers_is_used_by_the_script():
    attributes = panel_attributes()
    used = {kebab(name) for name in re.findall(r"\btext\.(\w+)", WISHLIST_JS)}
    assert sorted(attributes - used) == [], "the template carries texts nothing reads"


def codes_of(source: str) -> set[str]:
    return {quoted for expression in re.findall(r"detail=([^)\n]*)", source) for quoted in re.findall(r'"([a-z_]+)"', expression)}


def test_every_code_the_routers_can_answer_with_is_handled_by_the_script():
    """The codes (`detail`) of routers/wishlist.py and of POST /randomize are the contract with wishlist.js, an unhandled one would fall into the generic error."""
    randomize = PAGES_ROUTER.split("async def randomize")[1]
    codes = codes_of(ROUTER) | codes_of(randomize) | {"cooldown"}  # the cooldown answer is built by _cooldown() as a dict, not with detail=
    assert codes == {"busy", "steam_unavailable", "none_ticked", "wishlist_empty", "not_found", "no_games", "none_included", "folder_none_included", "folder_not_found", "cooldown"}, "a code was added or removed: update wishlist.js"
    for code in codes:
        assert f'"{code}"' in WISHLIST_JS, f"wishlist.js does not handle {code}"


def test_the_row_has_what_the_script_looks_for():
    """The script only reads the rows (it builds none): the classes and attributes it queries must stay in the template's row."""
    macro = INDEX.split("{% macro wishlist_row(game, order) %}")[1].split("{% endmacro %}")[0]
    for token in ("wishlist-name", "wishlist-price", "row-bought", "data-bought-appid", "data-appid", "autocomplete"):
        assert token in macro, f"the template row lost {token}"
    for token in (".wishlist-name", ".row-bought", "boughtAppid", "data-appid"):
        assert token in WISHLIST_JS, f"the script no longer looks for {token}"


def test_the_script_builds_no_rows_any_more():
    """The list is only ever rendered by the server (the fetch reloads the page), so a second copy of the row in the script would just drift."""
    assert "createElement" not in WISHLIST_JS


def test_the_limit_is_shown_under_the_count_from_the_setting_with_or_without_games(client, db, monkeypatch):
    html = page(client)
    assert '<span id="wishlist-limit" class="wishlist-limit">1000 games max</span>' in panel(html)  # nothing fetched yet, and it is still there
    assert html.index('id="wishlist-count"') < html.index('id="wishlist-limit"') < html.index('id="wishlist-status"')

    monkeypatch.setattr(settings, "max_wishlist_per_user", 25)
    add_wishlist(db, [(1, "Wanted", None)])
    assert '>25 games max</span>' in panel(page(client))  # the number is the setting's, never typed into the template


# ---- price text -------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cents", "expected"),
    [(999, "$9.99"), (0, "$0.00"), (5, "$0.05"), (100, "$1.00"), (123456, "$1,234.56"), (None, None), (-1, None)],
)
def test_prices_are_formatted_in_one_place(cents, expected):
    assert format_usd(cents) == expected

def test_the_cards_price_row_is_ruled_off_and_highlighted_on_sale(client):
    assert '<p id="game-card-price" class="gc-price" hidden></p>' in page(client)
    script = client.get("/static/js/game-card.js").text
    css = client.get("/static/css/library.css").text

    assert 'price.classList.toggle("on-sale", !!(priceEl && saleEl))' in script
    assert re.search(r"\.dialog \.gc-price \{[^}]*border-bottom: 1px solid var\(--color-border\)", css)
    on_sale = re.search(r"\.dialog \.gc-price\.on-sale \{([^}]*)\}", css)
    assert on_sale and "var(--color-accent)" in on_sale[1] and "font-weight: 600" in on_sale[1]

# ---- sorting (the order itself is wishlist.js's, checked in a browser; here: what it is given, and that it has something to press) ------------


def rows_data(html: str) -> dict[str, tuple[str, str, str]]:
    found = re.findall(r'<li data-appid="(\d+)" data-order="(\d+)" data-cents="(\d*)" data-off="(\d*)" data-added="\d*">', html)
    return {appid: (order, cents, off) for appid, order, cents, off in found}


def test_each_row_carries_its_alphabetical_place_price_and_running_discount(client, db):
    add_wishlist(db, [(3, "banana", 500), (1, "Apple", None), (4, "Free", 0)])
    ends = crud.utcnow() + datetime.timedelta(days=3)
    entries = [WishlistEntry(appid, 0, None) for appid in (1, 3, 4, 5, 6)]
    items = [StoreItem(1, "Apple", None), StoreItem(3, "banana", 500), StoreItem(4, "Free", 0),
             StoreItem(5, "On sale", 750, 1500, 50, ends), StoreItem(6, "Sale over", 750, 1500, 50, crud.utcnow() - datetime.timedelta(days=1))]
    crud.sync_wishlist(db, ME, entries, items, cap=1000)

    assert rows_data(panel(page(client))) == {
        "1": ("0", "", ""),  # no price known
        "3": ("1", "500", ""),
        "4": ("2", "0", ""),  # free is a price, not a missing one
        "5": ("3", "750", "50"),
        "6": ("4", "1500", ""),  # an ended sale sorts at the regular price and is no sale
    }


def test_the_sort_buttons_wait_for_the_script_and_name_their_directions(client, db):
    add_wishlist(db, [(1, "Wanted", 100)])
    html = panel(page(client))
    bar = html.split('id="wishlist-sort"')[1].split("</div>")[0]

    assert " hidden>" in bar.split("\n")[0]
    assert re.findall(r'data-sort="(\w+)" data-first="(\w+)"', bar) == [("name", "asc"), ("cents", "asc"), ("off", "desc"), ("added", "desc")]
    assert bar.count("data-label-asc=") == 4 and bar.count("data-label-desc=") == 4 and bar.count("data-unavailable=") == 3
    assert "refreshSortButtons();\n    applySearch();" in WISHLIST_JS.replace("\r\n", "\n")


def test_the_sort_direction_is_shown_with_the_panels_own_chevrons(client, db):
    add_wishlist(db, [(1, "Wanted", 100)])
    bar = panel(page(client)).split('id="wishlist-sort"')[1].split("</div>")[0]
    css = client.get("/static/css/library.css").text

    for button in bar.split("<button")[1:]:
        up, down = button.split('class="sort-up"')[1], button.split('class="sort-down"')[1]
        assert 'd="m18 15-6-6-6 6"' in up.split("</span>")[0] and 'd="m6 9 6 6 6-6"' in down.split("</span>")[0]
    assert ".wishlist-sort .sort-up, .wishlist-sort .sort-down { display: none;" in css
    assert '[aria-pressed="true"][data-direction="asc"] .sort-up' in css and '[aria-pressed="true"][data-direction="desc"] .sort-down' in css


def test_each_row_carries_the_moment_steam_says_it_was_wishlisted(client, db):
    """data-added is whole seconds since 1970 (UTC), the number the "Added" button sorts by; empty when Steam gave no date."""
    add_wishlist(db, [(1, "Apple", 100)])
    crud.sync_wishlist(db, ME, [WishlistEntry(1, 0, datetime.datetime(2026, 1, 2)), WishlistEntry(2, 0, None)],
                       [StoreItem(1, "Apple", 100), StoreItem(2, "Dated never", 200)], cap=1000)
    added = dict(re.findall(r'<li data-appid="(\d+)"[^>]*data-added="(\d*)"', panel(page(client))))

    assert added == {"1": str(int(datetime.datetime(2026, 1, 2, tzinfo=datetime.timezone.utc).timestamp())), "2": ""}


def test_the_list_starts_on_the_biggest_sale_until_a_sort_is_pressed():
    """The browser applies it (checked there); pinned here: it runs at load and after fresh prices, never over the person's own choice,
    and without any sale it leaves the alphabetical order alone."""
    js = WISHLIST_JS.replace("\r\n", "\n")
    assert "refreshSummary();\n  applyDefaultSort();\n  if (list.dataset.pricesStale !== undefined) {" in js
    assert "applyDefaultSort();\n    refreshSortButtons();\n  }\n\n  /* ---- ticks ---- */" in js
    assert "function applyDefaultSort() {\n    if (sortChosen) {\n      return;\n    }" in js
    assert "      sortChosen = true;\n" in js
    assert 'return b.dataset.sort === "off";' in js and 'sortRows("off", button.dataset.direction);' in js