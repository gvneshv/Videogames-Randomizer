"""The folders panel, the row button and the folder pop-ups on the index page: what the server renders, and that folders.js and the server stay in step.

What folders.js does (opening panels, the pop-ups, renaming, the picker) is checked in a real browser, not here.
Pinned here is what a browser check cannot cheaply keep pinned:
the markup, the escaping, and the lists of strings, ids and codes that must match between the script and the template.
"""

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
from app.doesthedogdie import logic
from app.achievements.catalogue import FAMILIES
from app.main import app
from app.steam.client import Game as SteamGame

ME = "76561198000000001"
BROWSER = {"accept": "text/html,application/xhtml+xml"}
ROOT = Path(__file__).resolve().parents[2]
FOLDERS_JS = (ROOT / "app" / "static" / "js" / "folders.js").read_text(encoding="utf-8")
FOLDERS_ROUTER = (ROOT / "app" / "routers" / "folders.py").read_text(encoding="utf-8")
INDEX = (ROOT / "app" / "templates" / "index.html").read_text(encoding="utf-8")
FOLDERS_CSS = (ROOT / "app" / "static" / "css" / "folders.css").read_text(encoding="utf-8")
WISHLIST_JS = (ROOT / "app" / "static" / "js" / "wishlist.js").read_text(encoding="utf-8")
RESIZER_JS = (ROOT / "app" / "static" / "js" / "column-resizer.js").read_text(encoding="utf-8")
GAME_CARD_JS = (ROOT / "app" / "static" / "js" / "game-card.js").read_text(encoding="utf-8")
LIBRARY_JS = (ROOT / "app" / "static" / "js" / "library.js").read_text(encoding="utf-8")
LIBRARY_CSS = (ROOT / "app" / "static" / "css" / "library.css").read_text(encoding="utf-8")
ICONS = (ROOT / "app" / "templates" / "_icons.html").read_text(encoding="utf-8")


def squash(source: str) -> str:
    """Source text without whitespace and without trailing commas, so a check does not care how an editor wraps the code.

    A formatter (Prettier, the IDE's "reformat on save") may spread a statement over several lines, add a trailing comma or wrap an expression in parentheses.
    None of that changes what the code does, so a test that pins a statement should not break on it.
    Use it on both sides: `squash(needle) in squash(JS)`. Only for code, never for text where a space matters.
    """
    return re.sub(r",(?=[\]\)}])", "", "".join(source.split()))


def has(*needles: str) -> bool:
    """True when every needle is in the card script, ignoring how the code is wrapped (see `squash`)."""
    haystack = squash(GAME_CARD_JS)
    return all(squash(needle) in haystack for needle in needles)
APP_CSS = (ROOT / "app" / "static" / "css" / "app.css").read_text(encoding="utf-8")


@pytest.fixture
def db(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    monkeypatch.setattr(settings, "media_dir", str(tmp_path / "media"))
    crud.get_or_create_user(session, ME)
    crud.upsert_owned_games(session, ME, [SteamGame(appid=n, name=f"Game {n}") for n in (10, 20, 30)])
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


def page(client) -> str:
    return client.get("/", headers=BROWSER).text


def open_tag(html: str, tag: str, element_id: str) -> str:
    found = re.search(rf'<{tag}\b[^>]*\bid="{re.escape(element_id)}"[^>]*>', html)
    assert found, f"no <{tag} id={element_id!r}> on the page"
    return found.group(0)


def is_hidden(tag: str) -> bool:
    """The bare `hidden` attribute on an opening tag (not a word inside a class or a text)."""
    return re.search(r"\shidden(?=[\s>])", tag) is not None


def kebab(name: str) -> str:
    return re.sub(r"([A-Z])", lambda m: "-" + m.group(1).lower(), name)


def make(db, name, appids=()):
    folder = crud.create_folder(db, ME, name, max_folders=20)
    if appids:
        crud.set_folder_members(db, ME, folder.id, list(appids), True)
    return folder


# ---- what the server renders -----------------------------------------------------------------------------------------------------


def test_the_folders_panel_sits_under_the_library_and_starts_closed(client):
    html = page(client)

    assert html.index('id="library-panel"') < html.index('id="folders-panel"') < html.index("</main>")
    assert 'class="side-column"' in html
    assert 'aria-expanded="true"' in open_tag(html, "button", "library-toggle")
    assert 'aria-expanded="false"' in open_tag(html, "button", "folders-toggle")
    assert is_hidden(open_tag(html, "div", "folders-body"))
    assert "is-collapsed" in open_tag(html, "aside", "folders-panel")
    assert "is-collapsed" not in open_tag(html, "aside", "library-panel")
    assert 'id="folder-new"' in html  # the + at the other end of the Folders head


def test_the_page_lists_the_folders_by_name_with_their_counts_and_marks_the_empty_one(client, db):
    make(db, "zebra", [10])
    make(db, "Alpha", [10, 20])
    make(db, "Nothing")

    html = page(client)
    listed = html.split('id="folder-list"')[1].split('id="folders-none"')[0]
    names = re.findall(r'<span class="folder-name" data-folder-name>([^<]*)</span>', listed)

    assert names == ["Alpha", "Nothing", "zebra"]
    rows = re.findall(r'<li class="folder([^"]*)" data-folder-id="(\d+)" data-count="(\d+)"', listed)
    assert [(klass.strip(), int(count)) for klass, _, count in rows] == [("", 2), ("is-empty", 0), ("", 1)]
    assert not is_hidden(open_tag(html, "ul", "folder-list"))
    assert is_hidden(open_tag(html, "p", "folders-none"))


def test_the_panel_carries_the_limits_the_script_checks_names_and_counts_against(client):
    tag = open_tag(page(client), "aside", "folders-panel")

    assert f'data-max="{settings.max_folders_per_user}"' in tag
    assert f'data-name-max="{crud.FOLDER_NAME_MAX}"' in tag
    assert settings.max_folders_per_user > 0 and crud.FOLDER_NAME_MAX > 0


def test_without_folders_the_panel_says_so_and_the_list_is_hidden(client):
    html = page(client)

    assert is_hidden(open_tag(html, "ul", "folder-list"))
    assert not is_hidden(open_tag(html, "p", "folders-none"))
    assert "You have no folders yet. Press + to make one." in html


def test_a_folder_count_leaves_out_hidden_games(client, db):
    make(db, "Mixed", [10, 20])
    crud.set_hidden(db, ME, [20], True)

    assert 'data-count="1"' in page(client)


def test_a_folder_name_is_escaped_everywhere_it_appears(client, db):
    make(db, "<b>x</b> & <script>alert(1)</script>")

    html = page(client)

    assert "<b>x</b>" not in html and "<script>alert(1)</script>" not in html
    assert html.count("&lt;b&gt;x&lt;/b&gt; &amp; &lt;script&gt;alert(1)&lt;/script&gt;") >= 4  # the name, and each button's hidden label


def test_every_library_row_has_a_folder_button_that_names_its_game(client):
    html = page(client)

    buttons = re.findall(r'<button type="button" class="row-folder" data-folder-appid="(\d+)"', html)
    assert buttons == ["10", "20", "30"]
    assert "Folders for Game 10" in html


def test_the_pop_ups_and_the_script_are_on_the_page(client):
    html = page(client)

    for dialog in ("folder-picker-dialog", "folder-games-dialog", "folder-delete-dialog", "folders-error-dialog"):
        assert f'<dialog id="{dialog}"' in html
    assert "data-auto-open" not in html.split('id="folder-picker-dialog"')[1].split('id="folders-error-dialog"')[0]
    assert '<script src="/static/js/folders.js" defer></script>' in html
    assert html.index("/static/js/library.js") < html.index("/static/js/folders.js")  # folders.js listens to an event library.js sends


def test_the_pop_up_forms_use_method_dialog_so_the_unapplied_ticks_guard_lets_them_through(client):
    """library.js stops every other form while ticks are unapplied; these never leave the page."""
    html = page(client)

    for form_id in ("folder-games-form",):
        assert 'method="dialog"' in open_tag(html, "form", form_id)


def test_the_template_row_is_the_same_markup_as_a_server_row(client, db):
    make(db, "Alpha", [10])
    html = page(client)

    template = html.split('<template id="folder-row-template">')[1].split("</template>")[0]
    server_row = html.split('<li class="folder"')[1].split("</li>")[0]

    def skeleton(markup: str) -> list[tuple[str, tuple[str, ...]]]:
        """Every tag with its classes, without the ids, counts and texts that differ from folder to folder."""
        tags = re.findall(r'<(\w+)([^>]*)>', markup)
        return [(tag, tuple(sorted(c for c in re.findall(r'class="([^"]*)"', attrs)[0].split() if c != "is-empty")) if 'class="' in attrs else ()) for tag, attrs in tags]

    assert skeleton(template.split('<li class="folder')[1].split("</li>")[0].split(">", 1)[1]) == skeleton(server_row.split(">", 1)[1])


def test_a_game_in_an_open_folder_comes_with_a_trash_button_that_names_game_and_folder(client):
    html = page(client)

    game = html.split('<template id="folder-game-template">')[1].split("</template>")[0]
    assert 'class="folder-game-remove"' in game and "trash-2" not in game  # the icon is the inline svg, not a name
    assert "<svg" in game and 'aria-hidden="true"' in game
    assert "Remove <span data-game-name></span> from <span data-folder-name></span>" in game
    assert 'title="Remove from this folder"' in game


def test_a_folder_row_has_the_active_word_between_its_name_and_its_buttons(client, db):
    crud.upsert_owned_games(db, ME, [SteamGame(appid=10, name="Game 10")])
    crud.create_folder(db, ME, "Co-op", max_folders=20)
    html = page(client)

    rows = [html.split('<li class="folder', 1)[1].split("</li>")[0], html.split('<template id="folder-row-template">')[1].split("</template>")[0]]
    for row in rows:  # the server's row and the script's copy
        assert row.count('class="folder-active"') == 1 and ">active</span>" in row
        assert row.index("folder-toggle") < row.index("folder-rename") < row.index('class="folder-active"') < row.index("folder-state") < row.index("folder-add")


def test_the_active_word_shows_for_an_open_folder_only(client):
    """CSS is the switch (folders.js already marks an open row `is-open`), so a closed folder, and a folder being renamed, must not show it."""
    assert re.search(r"^\.folder-active \{[^}]*display: none", FOLDERS_CSS, re.M)
    assert re.search(r"^\.folder\.is-open \.folder-active \{[^}]*display: inline-block", FOLDERS_CSS, re.M)
    assert re.search(r"^\.folder\.is-renaming \.folder-active \{[^}]*display: none", FOLDERS_CSS, re.M)
    assert re.search(r"toggle\(\"is-open\"", FOLDERS_JS)


def test_the_library_head_has_its_own_active_word_shown_only_when_the_pick_is_from_the_library_while_folders_are_on_screen(client):
    """With the Folders panel on screen and no folder open the pick is from the whole library, and the library's collapsed head says so.
    The word is in the library panel's head (not in the Folders panel), and CSS shows it only under `is-scope`, which folders.js sets."""
    html = page(client)
    library_head = html.split('id="library-panel"', 1)[1].split('<div class="panel-body"', 1)[0]
    assert library_head.count('class="library-active"') == 1 and ">active</span>" in library_head
    assert 'class="library-active"' not in html.split('id="folders-panel"', 1)[1]
    assert re.search(r"^\.library-active \{[^}]*display: none", FOLDERS_CSS, re.M)
    assert re.search(r"^\.library-panel\.is-scope \.library-active \{[^}]*display: inline-block", FOLDERS_CSS, re.M)
    assert 'libraryPanel.classList.toggle(\n      "is-scope"' in FOLDERS_JS


def test_the_main_panel_count_follows_the_scope_of_the_pick(client):
    """folders.js rewrites `#pool-count` and `#game-count` (both are on the page) from the library's rows:
    the saved tick (`defaultChecked`, never the unapplied one) and not completed, over the games of the open folders or, with none open, over all of them."""
    html = page(client)
    assert 'id="pool-count"' in html and 'id="game-count"' in html
    assert "box.defaultChecked && !li.classList.contains(\"completed\")" in FOLDERS_JS
    assert "poolCount.textContent = padded" in FOLDERS_JS and "gameCount.textContent = scope.size" in FOLDERS_JS
    # every redraw of the folders, and the switch back to the library, brings the numbers up to date
    assert FOLDERS_JS.count("updateCounts();") == 2


def test_the_small_visual_rules_of_the_folders_panel(client):
    """The + on the Folders head is drawn bigger than the page's icons, the pencil smaller than the name's letters,
    the rename field has a 1px ring inside its own box, and the checkbox of a choice row shows the row's pointer."""
    assert re.search(r"^\.panel-add \.icon \{[^}]*width: 1\.5rem; height: 1\.5rem", FOLDERS_CSS, re.M)
    assert re.search(r"^\.folder-rename \.icon \{[^}]*width: 0\.6rem; height: 0\.6rem", FOLDERS_CSS, re.M)
    assert re.search(r"^\.folder-input:focus \{[^}]*box-shadow: inset 0 0 0 1px var\(--color-accent\)", FOLDERS_CSS, re.M)
    assert re.search(r"^\.choice-list input \{[^}]*cursor: pointer", FOLDERS_CSS, re.M)


def test_the_pick_button_finds_the_open_folders_where_the_script_and_the_page_put_them(client):
    """wishlist.js sends the ids of `#folder-list > li.is-open[data-folder-id]` inside `#folders-body` while that body is shown:
    all of it is folders.js's and the template's."""
    html = page(client)
    assert 'id="folders-body"' in html and 'id="folder-list"' in html
    assert 'document.getElementById("folders-body")' in WISHLIST_JS
    assert '"#folder-list > li.is-open[data-folder-id]"' in WISHLIST_JS
    assert "dataset.folderId" in WISHLIST_JS and "dataset.folderId" in FOLDERS_JS  # the same attribute on both sides
    assert "folder_ids" in WISHLIST_JS
    assert 'new CustomEvent("folders:stale")' in WISHLIST_JS and 'addEventListener("folders:stale", ' in FOLDERS_JS  # the event that sends the page to read its folders again


def test_a_logged_out_visitor_gets_no_folders_panel(client):
    client.cookies.clear()

    html = client.get("/", headers=BROWSER).text

    assert "folders-panel" not in html and "folders.js" not in html


def test_a_person_with_no_games_has_no_sidebar_and_so_no_folders_panel(db, login_as):
    crud.get_or_create_user(db, "76561198000000009")
    app.dependency_overrides[get_db] = lambda: db
    try:
        c = TestClient(app)
        login_as(c, "76561198000000009")
        assert "folders-panel" not in c.get("/", headers=BROWSER).text
    finally:
        app.dependency_overrides.clear()


# ---- the width of the library column (js/column-resizer.js) -----------------------------------------------------------------------


def test_the_width_handle_is_a_focusable_separator_at_the_end_of_the_left_column(client):
    html = page(client)
    column = html.split('<div class="side-column">', 1)[1].split("{% block", 1)[0].split('<main class="panel main-panel">', 1)[0]
    handle = open_tag(column, "div", "column-resizer")
    assert 'class="col-resizer"' in handle and 'role="separator"' in handle and 'aria-orientation="vertical"' in handle
    assert 'tabindex="0"' in handle and "aria-label=" in handle  # the keyboard can reach it, and it has a name
    assert column.rstrip().rfind('id="column-resizer"') > column.rfind('id="folders-panel"')  # after the panels, inside the same column


def test_the_resizer_script_is_loaded_before_the_first_paint(client):
    """Not deferred and in the <head> (like theme.js), so a stored width is applied before anything is drawn and the column does not jump."""
    html = page(client)
    assert html.count('<script src="/static/js/column-resizer.js"></script>') == 1
    assert html.index("/static/js/column-resizer.js") < html.index("<body")


def test_a_visitor_with_no_library_gets_no_resizer(db):
    """No library, no left column, so no handle and no script."""
    app.dependency_overrides[get_db] = lambda: db
    try:
        client = TestClient(app)
        html = client.get("/", headers=BROWSER).text
    finally:
        app.dependency_overrides.clear()
    assert "column-resizer" not in html


def test_the_resizer_keeps_the_limits_of_the_grid_rule_and_one_storage_key():
    """The CSS enforces the limits (22.5rem, and the smaller of 40rem and 40vw); the script repeats them only for the keyboard's Home/End and the readout."""
    assert "clamp(22.5rem, var(--library-width, min(32vw, 30rem)), min(40rem, 40vw))" in APP_CSS
    assert "min = 22.5 * rem" in RESIZER_JS and "40 * rem" in RESIZER_JS and "0.4 * window.innerWidth" in RESIZER_JS
    assert 'STORAGE_KEY = "libraryWidth"' in RESIZER_JS and 'WIDTH_VAR = "--library-width"' in RESIZER_JS
    assert "--library-width" in APP_CSS


def test_the_resizer_has_every_key_it_promises_and_wraps_storage():
    for key in ("ArrowLeft", "ArrowRight", "Home", "End", "Enter"):
        assert f'"{key}"' in RESIZER_JS
    assert '"dblclick"' in RESIZER_JS and "setPointerCapture" in RESIZER_JS
    assert RESIZER_JS.count("try {") >= 3  # reading, writing and removing the stored width can all throw (private mode)
    assert 'getElementById("column-resizer")' in RESIZER_JS


def test_the_handle_shows_only_while_the_columns_are_side_by_side():
    """The same 60rem the grid stacks at: below it there is no column to resize."""
    assert re.search(r"^\.col-resizer \{ display: none;", FOLDERS_CSS, re.M)
    assert re.search(r"@media \(min-width: 60\.01rem\) \{\s*\.with-wishlist \.col-resizer \{ display: block; \}", FOLDERS_CSS)
    assert re.search(r"^\.side-column \{ position: relative;", FOLDERS_CSS, re.M)  # the handle is positioned against the column


# ---- the game card (js/game-card.js) ------------------------------------------------------------------------------------------------


def test_every_game_name_is_a_card_button_in_the_library_and_in_the_wishlist(client):
    """The name sits inside the row's label, so it is a `role=button` span the script can tell apart from the rest of the row."""
    html = page(client)
    library_names = re.findall(r'<span class="game-name"[^>]*>', html)
    assert library_names and all('role="button"' in n and 'tabindex="0"' in n for n in library_names)
    # the wishlist's rows come from a macro, and a test page may have none, so the template itself is read
    source = (ROOT / "app" / "templates" / "index.html").read_text(encoding="utf-8")
    assert 'class="wishlist-name game-name" role="button" tabindex="0"' in source


def test_the_game_card_dialog_holds_all_its_text_and_the_script_comes_after_it(client):
    html = page(client)
    dialog = html.split('<dialog id="game-card-dialog"', 1)[1].split("</dialog>", 1)[0]
    for attribute in (
        "data-status-pool", "data-status-unticked", "data-status-completed", "data-wishlist-ticked", "data-wishlist-unticked",
        "data-price=", "data-no-price", "data-link-store", "data-link-steamdb", "data-link-pcgw", "data-link-protondb",
    ):
        assert attribute in dialog
    for element_id in (
        "game-card-title", "game-card-status", "game-card-price", "game-card-links", "game-card-close", "game-card-cover", "game-card-cover-empty", "game-card-badges",
        "game-card-legend", "game-card-pick", "game-card-again", "game-card-released", "game-card-note", "game-card-description", "game-card-shots", "game-card-strip", "game-card-strip-prev",
        "game-card-strip-next", "game-card-tags",
    ):
        assert f'id="{element_id}"' in dialog
    # the larger view is a dialog of its own, after the card
    lightbox = html.split('<dialog id="game-card-lightbox"', 1)[1].split("</dialog>", 1)[0]
    for element_id in (
        "game-card-lightbox-img", "game-card-lightbox-count", "game-card-lightbox-prev", "game-card-lightbox-next", "game-card-lightbox-close",
    ):
        assert f'id="{element_id}"' in lightbox
    assert html.index('id="game-card-dialog"') < html.index('id="game-card-lightbox"') < html.index('/static/js/game-card.js')
    # Close sits outside the scrolling layout, so it is always in view
    assert dialog.index('id="game-card-close"') > dialog.index('class="gc-layout"') and dialog.split('id="game-card-close"')[0].count("</div>") >= 2
    assert html.index('id="game-card-dialog"') < html.index('/static/js/game-card.js')


def test_the_game_card_reads_every_data_attribute_the_dialog_defines():
    """The script's names (camelCase of the data-* names) and the dialog's must stay in step, in both directions."""
    html = (ROOT / "app" / "templates" / "index.html").read_text(encoding="utf-8")
    dialog = html.split('<dialog id="game-card-dialog"', 1)[1].split("</dialog>", 1)[0]
    defined = {re.sub(r"-(\w)", lambda m: m.group(1).upper(), name) for name in re.findall(r"data-([a-z-]+)=", dialog)}
    used = set(re.findall(r"text\.(\w+)", GAME_CARD_JS)) | set(re.findall(r'label: "(\w+)"', GAME_CARD_JS))
    assert defined == used


def test_the_game_card_cancels_the_label_click_and_builds_safe_links():
    """preventDefault keeps a click on the name from also ticking the game, links never put the name in an address, and they leave the site safely."""
    assert "event.preventDefault(); /* The name is inside" in GAME_CARD_JS
    assert '/^\\d+$/.test(appid)' in GAME_CARD_JS
    assert 'anchor.rel = "noopener noreferrer"' in GAME_CARD_JS and 'anchor.target = "_blank"' in GAME_CARD_JS
    assert "innerHTML" not in GAME_CARD_JS
    for host in ("store.steampowered.com/app/{appid}/", "steamdb.info/app/{appid}/", "pcgamingwiki.com/api/appid.php?appid={appid}", "protondb.com/app/{appid}"):
        assert f"https://" in GAME_CARD_JS and host in GAME_CARD_JS
    assert "box.defaultChecked" in GAME_CARD_JS  # the saved tick, which is what the pick uses


# ---- the script and the template agree -------------------------------------------------------------------------------------------


def _strings_the_script_reads() -> set[str]:
    direct = set(re.findall(r"(?<![\w.])text\.(\w+)", FOLDERS_JS))
    mapped = set(re.findall(r':\s*"(\w+)",\s*\n', FOLDERS_JS.split("var CODE_TEXT = {")[1].split("};")[0]))
    return direct | mapped


def test_every_text_the_script_reads_is_a_data_attribute_of_the_panel(client):
    tag = open_tag(page(client), "aside", "folders-panel")

    missing = sorted(name for name in _strings_the_script_reads() if f"data-{kebab(name)}=" not in tag)
    assert missing == [], f"folders.js reads texts the panel does not have: {missing}"


def test_every_data_attribute_of_the_panel_is_read_by_the_script(client):
    tag = open_tag(page(client), "aside", "folders-panel")
    used = {kebab(name) for name in _strings_the_script_reads()}

    unused = sorted(a for a in re.findall(r'\bdata-([\w-]+)=', tag) if a not in used)
    assert unused == [], f"the panel has data-* the script never reads (dead text): {unused}"


def test_every_id_the_script_looks_up_is_on_the_page(client):
    html = page(client)
    ids = set(re.findall(r'getElementById\("([\w-]+)"\)', FOLDERS_JS))

    missing = sorted(i for i in ids if f'id="{i}"' not in html)
    assert missing == [], f"folders.js looks for ids the page does not have: {missing}"


def test_the_codes_of_the_folder_endpoints_are_the_ones_the_script_handles():
    codes = set(re.findall(r'^    "(\w+)": \d{3},$', FOLDERS_ROUTER, flags=re.M))
    handled = set(re.findall(r"^    (\w+): \"\w+\",$", FOLDERS_JS.split("var CODE_TEXT = {")[1].split("};")[0], flags=re.M))

    assert codes == handled, "a folder error code was added or removed: update CODE_TEXT in folders.js and the panel's strings"


def test_the_script_builds_no_markup_from_text():
    """Names are data.
    `textContent` and `createElement` only: a folder called `<img onerror=...>` must stay a name."""
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert forbidden not in FOLDERS_JS


def test_the_game_card_asks_the_server_for_the_details_of_that_game_only_and_ignores_late_answers():
    assert has('fetch("/games/" + appid + "/details"')
    assert has('credentials: "same-origin"')
    # the request is made only for a numeric appid, after the card is open
    squashed = squash(GAME_CARD_JS)
    assert squashed.index(squash("dialog.showModal();")) < squashed.index(squash("loadDetails(appid);"))
    assert has("if (/^\\d+$/.test(appid)) { startLoading(); loadDetails(appid); }")
    # an answer for a game that is no longer shown (another card opened, or the card closed) is dropped
    assert has("var mine = generation;") and squash(GAME_CARD_JS).count(squash("if (mine === generation)")) == 4  # details: answer and failure; warnings: answer and failure
    assert has('dialog.addEventListener("close", function () {\n    generation += 1;')


def test_the_game_card_only_takes_images_from_valves_two_hosts_and_never_puts_text_in_as_markup():
    """The same two hosts as the Content-Security-Policy (app/security.py); anything else in an answer is dropped, and every text goes through textContent."""
    assert has('var IMAGE_HOSTS = ["https://cdn.cloudflare.steamstatic.com/", "https://shared.akamai.steamstatic.com/"];')
    # a prefix match, not "contains"
    assert has('typeof url === "string" && IMAGE_HOSTS.some(function (host) { return url.indexOf(host) === 0; })')
    assert has("return allowedImage(url) && coverSeen.indexOf(url) === -1;", "filter(allowedImage)")
    for forbidden in ("innerHTML", "insertAdjacentHTML", "outerHTML", "document.write", "eval("):
        assert forbidden not in GAME_CARD_JS
    assert has('description.textContent = typeof data.description === "string"')
    assert "innerText" not in GAME_CARD_JS and has('new DOMParser().parseFromString(value, "text/html").documentElement.textContent')


def test_the_game_card_shows_an_unknown_rating_as_no_data_and_not_as_a_made_up_one():
    for word in ("verified", "playable", "unsupported", "unknown"):
        assert has(f'{word}: {{ label: "deck')
    for word in ("platinum", "gold", "silver", "bronze", "borked", "pending"):
        assert has(f'{word}: {{ label: "proton')
    assert has("Object.prototype.hasOwnProperty.call(DECKS, data.deck)", "Object.prototype.hasOwnProperty.call(PROTON_TIERS, data.protondb)")
    assert has("text.deckNone", "text.protonNone")


def test_the_game_card_rating_words_match_what_the_server_sends():
    """The words the script knows are the words `routers/game_details.py` and `steam/client.py` produce, in both directions."""
    from app.routers.game_details import DECK_WORDS
    from app.steam.client import PROTONDB_TIERS

    assert set(re.findall(r"(\w+): \{ label: \"deck", GAME_CARD_JS)) == set(DECK_WORDS.values())
    assert set(re.findall(r"(\w+): \{ label: \"proton", GAME_CARD_JS)) == set(PROTONDB_TIERS)


def test_the_game_card_styles_use_theme_tokens_only():
    css = (ROOT / "app" / "static" / "css" / "library.css").read_text(encoding="utf-8")
    card_css = "\n".join(line for line in css.splitlines() if ".gc-" in line or "game-card" in line)
    assert card_css and not re.search(r"#[0-9a-fA-F]{3,8}\b|rgb\(|hsl\(", card_css)

# ---- the card's icons, cover and screenshots -------------------------------------------------------------------------------------


def test_every_id_the_card_script_looks_up_is_on_the_page(client):
    html = page(client)
    ids = set(re.findall(r'getElementById\("([\w-]+)"\)', GAME_CARD_JS))

    assert ids and sorted(i for i in ids if f'id="{i}"' not in html) == []


def test_every_symbol_the_card_script_draws_is_in_the_sprite_and_every_symbol_is_used(client):
    """`<use href="#x">` of an unknown id draws nothing and raises nothing, so a typo would be an empty badge."""
    html = page(client)
    in_sprite = set(re.findall(r'<symbol id="(gc-i-[\w-]+)"', html))
    in_script = set(re.findall(r'"(gc-i-[\w-]+)"', GAME_CARD_JS))

    assert in_script == in_sprite == {"gc-i-paws", "gc-i-slash"}


def test_every_picture_a_badge_names_has_a_stylesheet_rule_and_a_file_and_no_file_is_left_over():
    """A masked <span> whose rule or file is missing does not fail quietly: with no rule it is a solid square of the state's colour, with no file it is nothing.
    So the names in the script, the rules in library.css and the files in static/icons/icons8/ have to be the same set."""
    css = (ROOT / "app" / "static" / "css" / "library.css").read_text(encoding="utf-8")
    folder = ROOT / "app" / "static" / "icons" / "icons8"
    glyphs = set(re.findall(r'glyph: "(\w+)"', GAME_CARD_JS)) | set(re.findall(r'badge\(\s*"(\w+)",', GAME_CARD_JS))
    marks = set(re.findall(r'mark: "(\w+)"', GAME_CARD_JS)) - {"slash"}
    glyphs |= set(re.findall(r'one\(\s*"(\w+)",', GAME_CARD_JS))  # the two player badges
    glyphs -= {"paws"}  # a sprite drawing, not a PNG
    links = dict(re.findall(r'\.card-links a\[data-site="(\w+)"\]::before \{ -webkit-mask-image: url\("\.\./icons/([\w/]+\.\w+)"\); mask-image: url\("\.\./icons/\2"\); \}', css))
    assert set(links) == set(re.findall(r'site: "(\w+)"', GAME_CARD_JS)) == {"store", "steamdb", "pcgw", "protondb"}
    assert all((folder.parent / path).is_file() for path in links.values())
    link_files = {path.split("/")[1] for path in links.values() if path.startswith("icons8/")}

    assert glyphs == {"linux", "mac", "deck", "spider", "snake", "bug", "dog", "cat", "horse", "rat", "shark", "crocodile", "ghost", "clown", "doll", "single", "multi"}
    assert marks == {"tick", "scales"}
    for name in glyphs:
        rule = rf'\.gc-glyph\[data-glyph="{name}"\] \{{ -webkit-mask-image: url\("\.\./icons/icons8/{name}\.png"\); mask-image: url\("\.\./icons/icons8/{name}\.png"\); \}}'
        assert re.search(rule, css), name
    for name in marks:
        url = rf'url\("\.\./icons/icons8/{name}\.png"\)'  # both spellings: the prefixed one alone would hide a broken plain one
        assert re.search(rf'\.gc-mark\[data-mark="{name}"\]::after \{{[^}}]*-webkit-mask-image: {url}; mask-image: {url}; \}}', css), name
    # Two more kinds of file that are not CSS glyphs: the PEGI age marks (an <img>, coloured by PEGI) and the PC mark of the Metacritic score (its own mask, .gc-platform).
    pegi_list = re.search(r"var PEGI_MARKS = \[(.*?)\];", GAME_CARD_JS, re.S)
    assert pegi_list, "game-card.js lost its PEGI_MARKS list"
    pegi_files = {f"pegi-{age}.png" for age in re.findall(r'"(\d+)"', pegi_list.group(1))}
    assert pegi_files == {"pegi-3.png", "pegi-7.png", "pegi-12.png", "pegi-16.png", "pegi-18.png"}
    assert set(re.findall(r'\.gc-platform\[data-platform="(\w+)"\]', css)) == {"pc"}
    # And the achievements' pictures (app/achievements/catalogue.py), drawn by js/achievements.js with the same mask trick.
    achievement_files = {f"{tier.icon}.png" for family in FAMILIES for tier in family.tiers}
    assert sorted(path.name for path in folder.iterdir()) == sorted({f"{name}.png" for name in glyphs | marks} | link_files | pegi_files | {"pc.png"} | achievement_files)
    assert all((folder / f"{name}.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" for name in glyphs | marks)


def test_a_badge_state_is_never_told_by_colour_alone():
    """Tick = yes, scales = partly, slash = no, greyed out = no data; the words are the tooltip and hidden text.
    The stylesheet does the greying."""
    assert has('mark = { good: "tick", ok: "scales", bad: "slash", none: "slash" }[state];')
    assert has("item.title = words;", 'hidden.className = "visually-hidden";')
    css = (ROOT / "app" / "static" / "css" / "library.css").read_text(encoding="utf-8")
    assert re.search(r'\.gc-badge\[data-state="unknown"\] \.gc-icon, \.gc-badge\[data-state="nodata"\] \.gc-icon, \.gc-badge\[data-state="unlisted"\] \.gc-icon \{ opacity: 0\.\d+; \}', css)
    assert "@media (forced-colors: active)" in css  # without it the masked layers vanish in Windows contrast themes


def test_the_content_warnings_have_their_own_field_with_a_button_a_loader_and_the_credit():
    """The field is hidden until the details answer says the feature is on; the button asks the server, never DoesTheDogDie itself; the credit is a real link."""
    for element in ("game-card-phobia", "game-card-phobia-check", "game-card-phobia-loader", "game-card-phobia-badges", "game-card-phobia-legend", "game-card-phobia-note"):
        assert f'id="{element}"' in INDEX, element
        assert f'getElementById("{element}")' in GAME_CARD_JS, element
    assert re.search(r'<section class="gc-phobia" id="game-card-phobia"[^>]*hidden>', INDEX)
    assert 'Powered by <a href="https://www.doesthedogdie.com" target="_blank" rel="noopener noreferrer">DoesTheDogDie.com</a>' in INDEX
    assert has('fetch("/games/" + appid + "/content-flags", {', 'method: "POST",')
    assert not re.search(r"https?://[^\"' ]*doesthedogdie", GAME_CARD_JS, re.I)  # the browser never contacts them: no address of theirs in the script
    assert has("if (!flags || flags.enabled !== true) {")  # without a key on the server the field stays hidden
    assert has("answers[appid].content_flags = data;")  # a late answer is kept for when the person comes back to the game


def test_the_content_warning_badges_use_marks_and_never_say_safe():
    """Reported = tick, disputed = scales, absent = slash, no data = greyed icon (the stylesheet), and the words are a tooltip and hidden text like the platform badges."""
    assert has('reported: { mark: "tick", label: "warnReported" }', 'disputed: { mark: "scales", label: "warnDisputed" }')
    assert has('absent: { mark: "slash", label: "warnAbsent" }', 'nodata: { mark: "", label: "warnNodata" }', 'unlisted: { mark: "", label: "warnUnlisted" }')
    for attribute in ("reported", "absent", "disputed", "nodata", "unlisted"):
        words = re.search(rf'data-warn-{attribute}="([^"]*)"', INDEX)
        assert words is not None and "{topic}" in words.group(1), attribute
        assert "{yes}" not in words.group(1) and "{no}" not in words.group(1), attribute  # no vote counts in the words: duplicate items on their site are added up
    for glyph in ("spider", "snake", "paws"):
        assert f'glyph: "{glyph}"' in GAME_CARD_JS, glyph
    attributes = re.findall(r'data-(?:warn|cap|phobia)-[a-z-]+="([^"]*)"', INDEX)
    assert attributes and not any(re.search(r"\b(safe|confirmed|verified|guarantee)", words, re.I) for words in attributes)
    css = (ROOT / "app" / "static" / "css" / "library.css").read_text(encoding="utf-8")
    for state in ("reported", "disputed", "absent", "nodata", "unlisted"):
        assert f'.gc-badge[data-state="{state}"]' in css, state


def has_in(source, *pieces):
    return all(squash(piece) in squash(source) for piece in pieces)


def test_the_other_badge_is_a_button_that_opens_a_badge_per_creature():
    for element in ("game-card-creatures", "game-card-creatures-list", "game-card-creatures-legend", "game-card-creatures-close"):
        assert f'id="{element}"' in INDEX, element
        assert f'getElementById("{element}")' in GAME_CARD_JS, element
    for key in logic.OTHER_CREATURES:  # a creature the server sends and the page does not list would be silently lost
        entry = re.search(rf'\{{\s*key:\s*"{key}",\s*glyph:\s*"[a-z]+",\s*label:\s*"cap{key.title()}",?\s*\}}', GAME_CARD_JS)
        assert entry is not None, key
        assert f'data-cap-{key}="' in INDEX, key
    for state in ("reported", "disputed", "absent", "nodata", "unlisted"):
        assert f'data-warn-other-{state}="' in INDEX, state
    assert has('button.setAttribute("aria-haspopup", "dialog");', "creatureDialog.showModal();")
    assert has("if (creatureDialog.open) {\n creatureDialog.close();")  # another game's card never keeps this one's list open


def test_the_creature_badges_link_to_the_games_page_there_only_when_it_is_known():
    """"Check yourself": the game's own page on DoesTheDogDie.com can hold topics we do not read (The Long Dark has only a general "does an animal die").
    The address is built from the answer's `item` (a whole positive number), and the base address is the template's, not the script's."""
    assert 'data-ddd-page="https://www.doesthedogdie.com/media/"' in INDEX
    assert 'data-warn-check="' in INDEX
    assert "gc-ddd-link" not in INDEX + GAME_CARD_JS  # the badges are the links: a separate "check it yourself" line was redundant and is gone
    assert has_in(GAME_CARD_JS, "return Number.isInteger(item) && item > 0 ? text.dddPage + item : null;")  # nothing but a number can end up in the address
    assert has_in(GAME_CARD_JS, "dddUrl = pageUrl(flags.item);")
    assert has_in(GAME_CARD_JS, 'link.target = "_blank";', 'link.rel = "noopener noreferrer";')
    assert has_in(GAME_CARD_JS, "if (dddUrl) {\n linksToPage(item, caption);")  # no page known, no link: no dead ends
    assert has_in(GAME_CARD_JS, "dddUrl = null;")  # another game's card never keeps this game's page
    assert not has_in(GAME_CARD_JS, "linksToPage(item, text[warning.label])")  # the "other" badge stays the pop-up's button


def test_a_long_game_name_never_runs_under_the_row_buttons():
    css = (ROOT / "app" / "static" / "css" / "library.css").read_text(encoding="utf-8")

    assert re.search(r"\.library-list \.game-name\s*\{[^}]*min-width:\s*0;[^}]*overflow-wrap:\s*anywhere", css)
    assert re.search(r"\.library-list\s*\{\s*container-type:\s*inline-size", css)  # without it the narrow-list spacing never applies
    assert "@container (max-width:" in css


def test_the_loader_is_a_row_of_random_characters_that_stands_still_for_reduced_motion():
    assert 'class="gc-matrix" id="game-card-phobia-loader" aria-hidden="true" hidden' in INDEX
    assert has("matrixTimer = window.setInterval(matrixStep, MATRIX_TICK_MS);")
    assert has('if (!window.matchMedia("(prefers-reduced-motion: reduce)").matches && matrixTimer === null) {')  # no timer, so no motion, when less motion was asked for
    assert has("matrixCells[i].textContent = matrixCells[i - 1].textContent;", "matrixCells[0].textContent = randomChar();")  # runs left to right
    assert squash(GAME_CARD_JS).count(squash("stopMatrix();")) >= 2  # in hidePhobia (reset and every answer) and on failure: the timer never outlives the loader
    css = (ROOT / "app" / "static" / "css" / "library.css").read_text(encoding="utf-8")
    rule = re.search(r"\.gc-matrix \{[^}]*\}", css)
    assert rule is not None and "background" not in rule.group(0)  # no background of its own


def test_the_card_border_has_a_sliding_light_that_stops_for_reduced_motion():
    css = (ROOT / "app" / "static" / "css" / "library.css").read_text(encoding="utf-8")
    assert '@property --gc-angle { syntax: "<angle>";' in css and "@keyframes gc-spin { to { --gc-angle: 360deg; } }" in css
    assert re.search(r"\.dialog\.game-card \{ border: 3px solid transparent;[^}]*conic-gradient\(from var\(--gc-angle\)[^}]*animation: gc-spin 5s linear infinite;", css)
    assert "@media (prefers-reduced-motion: reduce) { .dialog.game-card { animation: none; } }" in css


def test_the_key_lines_are_set_apart_and_the_content_warnings_sit_under_the_availability_badges():
    css = (ROOT / "app" / "static" / "css" / "library.css").read_text(encoding="utf-8")
    legend = re.search(r"\.dialog \.gc-legend \{[^}]*\}", css)
    assert legend is not None and "border" not in legend.group(0)  # a line above it read as part of the ProtonDB button
    assert "margin: 1rem 0 0;" in legend.group(0)  # `.dialog p` (app.css) is more specific than a bare `.gc-legend` and zeroed this margin, hence the `.dialog` in front
    assert "\n.dialog p { margin: 0 0 1rem; }" in (ROOT / "app" / "static" / "css" / "app.css").read_text(encoding="utf-8")  # the rule being outranked: if it goes, the prefix may too
    assert "  .dialog .gc-side > .gc-legend { grid-column: 2; margin-top: 0; }" in css and "  .gc-side .gc-cover-box { grid-row: 1 / span 2; }" in css  # phones: the key sits right under the badges, beside the cover
    assert "Dashed" not in INDEX and INDEX.count("Greyed out: no data.") == 2
    side = INDEX[INDEX.index('<aside class="gc-side"'):INDEX.index('<div class="gc-main"')]
    assert side.index('id="game-card-legend"') < side.index('id="game-card-phobia"')  # same column, below the platform badges and their key
    assert "Check for creatures" in INDEX


def test_the_wishlist_has_a_search_that_only_hides_rows():
    assert re.search(r'\{\{ search_box\("wishlist-search", [^)]*"Search your wishlist"', INDEX)
    assert 'id="wishlist-no-matches" class="wishlist-note" hidden' in INDEX
    wishlist_js = (ROOT / "app" / "static" / "js" / "wishlist.js").read_text(encoding="utf-8")
    assert has_in(wishlist_js, "li.hidden = !match;", 'search.addEventListener("input", applySearch);', "applySearch();\n    if (fetched !== undefined) {")
    assert 'search.closest(".search-box").hidden = rows.length === 0;' in wishlist_js  # the field's box hides, so the clear button goes with it

def test_the_cover_starts_from_the_appid_and_falls_back_to_the_header_image():
    """The script starts loading the cover before the answer arrives, so its two addresses must be the server's."""
    from app.routers.game_details import COVER_URL, HEADER_URL

    for url in (COVER_URL, HEADER_URL):
        assert has(f'"{url}"'), url
    assert has("cover.addEventListener(\"error\"", "coverEmpty.textContent = text.noCover;")
    # the addresses Steam names (newer games keep their images in a hash-named folder, where the fixed addresses answer 404) go to the front of the line,
    # and a cover that is loading or loaded is never interrupted: they are only queued, and the card is started again only when it had already given up
    assert has("queueCovers(Array.isArray(data.cover_more) ? data.cover_more : [], true);", "if (exhausted && coverQueue.length) {")
    assert has('cover.dataset.kind = cover.naturalWidth > cover.naturalHeight ? "wide" : "tall";')
    # the address that worked is remembered and tried first the next time the same game is opened
    assert has("coverWorked[appidShown] = cover.src;", "coverWorked[appid],")
    # an event from a cover that is no longer the one shown is ignored
    assert GAME_CARD_JS.count("cover.dataset.generation === String(generation)") == 2


def test_the_screenshots_are_a_lazy_strip_with_a_larger_view_on_click():
    assert has('image.loading = "lazy";', 'image.decoding = "async";')
    # a thumbnail that fails falls back to the full image, and only the larger view asks for the full image first
    assert has("if (image.src !== url) {", "image.src = thumbUrl(url);", "lightboxImg.src = shotUrls[shotIndex];")
    assert has("lightbox.showModal();") and has('event.target === lightbox')
    assert has('event.key === "ArrowLeft"', 'event.key === "ArrowRight"')
    # the strip's arrows appear only where there is something to scroll to, and the scrolling stays still for people who ask for less motion
    assert has("stripPrev.hidden = strip.scrollLeft <= 1;", 'prefers-reduced-motion: reduce')


# ---- the card on a random pick ---------------------------------------------------------------------------------------------------


WISHLIST_JS = (ROOT / "app" / "static" / "js" / "wishlist.js").read_text(encoding="utf-8")


def test_both_pick_buttons_offer_the_pick_to_the_card_and_fall_back_to_the_plain_dialog():
    """The card cancels the event to say it has shown the pick; if nobody does (no card on the page), the old dialog still answers."""
    assert re.sub(r"\s+", "", 'new CustomEvent("gamecard:pick", { cancelable: true') in re.sub(r"\s+", "", WISHLIST_JS)
    assert WISHLIST_JS.count("showInCard(") == 3  # the definition and the two picks
    for mode, again in (("buy", "pickNext"), ("play", "pickLibrary")):
        assert re.sub(r"\s+", "", f'if (!showInCard("{mode}", result.body.appid, result.body.name, {again})') in re.sub(r"\s+", "", WISHLIST_JS)
    assert "say(text.titlePlaying" in WISHLIST_JS and "text.titlePick," in WISHLIST_JS  # the fallback is still there
    # cancelling the event is what tells wishlist.js "I have shown it": the other preventDefault() in the file belongs to a click, so match this one with what follows it
    assert has('document.addEventListener("gamecard:pick"', "event.preventDefault(); var box = document.querySelector(", "pickNote.hidden = !pick;", "againBtn.hidden = !pickAgain;")
    assert has('typeof dialog.showModal !== "function"')  # a browser without <dialog> keeps the plain alert


def test_a_card_opened_by_a_pick_starts_hidden_and_a_pick_looks_the_game_up_in_the_right_list(client):
    html = page(client)

    assert re.search(r'<p id="game-card-pick" class="gc-pick" hidden>', html) and re.search(r'<button[^>]*id="game-card-again" hidden>Pick again</button>', html)
    # a library pick finds its row in the library, a wishlist pick in the wishlist: the same appid can be in both
    assert has('(pick.mode === "buy" ? "#wishlist-panel" : "#library-panel")')
    assert has("/^\\d+$/.test(appid)")  # only digits go into the selector


def test_the_wishlist_search_sits_under_the_heading_like_the_librarys():
    panel = INDEX[INDEX.index('<h2 id="wishlist-title">'):INDEX.index('<ul id="wishlist"')]
    assert panel.index('search_box("wishlist-search"') < panel.index('class="library-meta"') < panel.index('id="wishlist-limit"')


def test_the_loader_draws_with_the_shipped_subset_font_and_every_character_is_in_it():
    fonts = ROOT / "app" / "static" / "fonts"
    assert (fonts / "m-plus-1-code-matrix.woff2").is_file() and (fonts / "OFL-m-plus-1-code.txt").is_file()
    css = (ROOT / "app" / "static" / "css" / "fonts.css").read_text(encoding="utf-8")
    assert 'font-family: "M PLUS 1 Code";' in css and 'url("../fonts/m-plus-1-code-matrix.woff2")' in css
    match = re.search(r'var MATRIX_CHARS =\s*"([^"]+)";', GAME_CARD_JS)  # \s*: a formatter moves a string this long onto its own line
    assert match is not None
    for char in match.group(1):
        assert 0x30A2 <= ord(char) <= 0x30F3, char  # katakana only, inside the unicode-range of the @font-face: no digit or sign (they read as plain text next to the katakana)
    assert "https://" not in css.split("M PLUS 1 Code")[-1]  # self-hosted: no Google Fonts request


def test_the_folder_button_is_marked_only_on_the_rows_of_games_that_are_in_a_folder(client, db):
    make(db, "Mixed", [10, 20])

    html = page(client)

    for appid, marked in ((10, True), (20, True), (30, False)):
        button = re.search(rf'<button[^>]*class="row-folder"[^>]*data-folder-appid="{appid}"[^>]*>', html)
        assert button is not None, appid
        assert (" data-in-folder" in button.group(0)) is marked, appid


def test_the_marked_folder_button_has_its_look_and_its_pop_and_the_script_refreshes_it_after_a_change():
    css = squash(LIBRARY_CSS)
    assert squash(".row-folder[data-in-folder] {") in css and "color-mix(insrgb,var(--color-accent)" in css
    assert squash("@keyframes folder-pop") in css and squash(".row-folder.folder-pop { animation: folder-pop 0.2s ease-out; }") in css
    assert squash("@media (prefers-reduced-motion: reduce) { .row-folder.folder-pop { animation: none; } }") in css
    js = squash(FOLDERS_JS)
    assert squash('var result = await api("/games/in-folders");') in js
    assert squash('if (body !== undefined && response.ok && url.indexOf("/folders") === 0) { refreshBadges(); }') in js
    assert squash('button.toggleAttribute("data-in-folder", now);') in js
    assert squash("if (now && !before) {") in js  # the pop is only for a game that just got its first folder


def test_the_jump_to_completed_button_is_in_the_library_bar_and_follows_the_divider():
    assert re.search(r'<button type="button" class="btn" id="jump-completed" data-label-completed="Jump to Completed" data-label-top="Jump to top" hidden>Jump to Completed</button>', INDEX)
    js = squash(LIBRARY_JS)
    assert squash("jumpBtn.hidden = divider.hidden;") in js  # no completed games, nothing to jump to
    assert squash('jumpBtn.addEventListener("click", jumpToCompleted);') in js
    assert squash("list.scrollTo({") in js  # only the list scrolls, never the page


def test_a_click_outside_the_game_card_closes_it_but_a_text_selection_that_ends_outside_does_not():
    assert has("event.target === dialog", "event.clientX < box.left", "event.clientY > box.bottom")
    assert has('dialog.addEventListener("pointerdown", function (event) { pressedOutside = outsideCard(event); });')
    assert has("if (pressedOutside && outsideCard(event)) { dialog.close(); }")  # both the press and the release must be outside


def test_the_old_check_it_yourself_link_is_gone_and_the_badges_still_link_to_the_page():
    assert "gc-ddd-link" not in INDEX + GAME_CARD_JS + LIBRARY_CSS
    assert "data-warn-check-link" not in INDEX
    assert has("linksToPage")


def test_the_jump_button_switches_between_completed_and_top_by_what_is_on_screen():
    assert 'data-label-completed="Jump to Completed" data-label-top="Jump to top"' in INDEX
    js = squash(LIBRARY_JS)
    assert squash("jumpsToTop = done > open;") in js  # more completed rows in view than open ones: offer the top
    assert squash('jumpBtn.textContent = jumpBtn.dataset[jumpsToTop ? "labelTop" : "labelCompleted"];') in js
    assert squash("var gap = jumpsToTop ? -list.scrollTop :") in js
    assert squash('list.addEventListener("scroll", function () {') in js  # the label follows the scrolling
    assert squash("if (row.li.hidden) { return; }") in js  # rows a search hid are not "on screen"


def test_the_wishlist_counter_rolls_like_the_library_ones():
    js = squash((ROOT / "app" / "static" / "js" / "wishlist.js").read_text(encoding="utf-8"))
    assert squash("window.Motion.odometer(countEl, summary);") in js
    assert squash("countEl._odo = null;") in js  # the empty state must not leave stale rolled digits behind


def test_counters_are_padded_with_zeros_to_the_width_of_their_total_so_a_digit_never_changes_the_width():
    library = squash(LIBRARY_JS)
    assert squash('return String(value).padStart(String(total).length, "0");') in library
    assert squash('.replace("{selected}", padded(selected, rows.length))') in library
    assert library.count(squash("showCount(poolCount, padded(data.pool_size, poolTotal()));")) == 2  # after Apply and after a pick
    assert squash('var padded = String(pooled).padStart(String(scope.size).length, "0");') in squash(FOLDERS_JS)
    wishlist = squash((ROOT / "app" / "static" / "js" / "wishlist.js").read_text(encoding="utf-8"))
    assert squash('ticked: String(ticked).padStart(String(rows.length).length, "0")') in wishlist
    assert '{{ "%0*d"|format(game_count|string|length, included_count) }}' in INDEX  # the first paint, before any script, is padded the same way


def test_the_server_renders_the_pool_badge_padded(client, db):
    make(db, "Mixed", [10, 20])
    html = page(client)
    badge = re.search(r'<span class="badge" id="pool-count">(\d+)</span>\s*of <span id="game-count">(\d+)</span>', html)
    assert badge and len(badge.group(1)) == len(badge.group(2))


def test_a_narrow_row_hides_the_end_of_a_long_name_and_the_card_shows_a_sale_with_its_end():
    css = squash(LIBRARY_CSS)
    assert squash("@container (max-width: 17rem) { .library-list label { min-width: 0; } .library-list .game-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } }") in css
    assert squash(".wishlist-price.on-sale { color: var(--color-accent); font-weight: 600; }") in css
    assert 'data-sale="Store price: {price}, {sale} off the regular {original}"' in INDEX
    assert 'data-sale-ends="Store price: {price}, {sale} off the regular {original}, sale ends {ends}"' in INDEX
    card = squash(GAME_CARD_JS)
    assert squash("fill(saleEl.dataset.ends ? text.saleEnds : text.sale, {") in card


def test_the_facts_under_the_title_have_their_words_in_the_template_and_no_row_for_what_is_unknown():
    assert re.search(r'<dl id="game-card-info" class="gc-info" hidden></dl>', INDEX)
    for key in ("developer", "publisher", "reviews", "reviews-value", "dlc", "dlc-count", "dlc-of", "metacritic", "age", "pegi"):
        assert f'data-info-{key}="' in INDEX, key
    assert has("infoList.replaceChildren();")  # another game's card never shows this one's facts
    assert has("fillInfo(data.info || {});", 'if (typeof info.metacritic === "number") {', "if (info.pegi) {", "infoList.hidden = !infoList.firstChild;")
    assert re.search(r'<ul class="gc-badges gc-players" id="game-card-players" hidden></ul>', INDEX)
    for key in ("cap-single", "badge-single", "badge-no-single", "badge-single-unknown", "cap-multi", "badge-multi", "badge-no-multi", "badge-multi-unknown"):
        assert f'data-{key}="' in INDEX, key
    assert has("playerBadges.replaceChildren();", 'var state = !players ? "unknown" : present ? "good" : "none";', "fillPlayers((data.info || {}).players || null);")
    assert has_in(GAME_CARD_JS, "definition.textContent = value;")  # names from Steam go in as text, never as markup
    css = (ROOT / "app" / "static" / "css" / "library.css").read_text(encoding="utf-8")
    assert ".gc-info[hidden] { display: none; }" in css  # `display: grid` would otherwise beat the hidden attribute
    assert "@media (forced-colors: active) { .dialog.game-card { background: Canvas;" in css



def test_the_dlc_row_opens_a_pop_up_of_add_ons_and_an_add_on_links_to_its_base_game():
    for element in ("game-card-dlc", "game-card-dlc-list", "game-card-dlc-more", "game-card-dlc-close"):
        assert f'id="{element}"' in INDEX and f'getElementById("{element}")' in GAME_CARD_JS, element
    assert 'data-dlc-more="and {count} more on the Steam store"' in INDEX and "data-dlc-open=" in INDEX
    # only a list that has names opens anything; each line is a link built from the id (never from the name), opened in a new tab without the opener
    assert has("if (names.length) {", "dlcDialog.showModal();", "fillDlc(names, info.dlc_count);")
    assert has("link.href = address;", "name.textContent = entry.name;")
    assert has('link.target = "_blank"; link.rel = "noopener noreferrer"; var image = document.createElement("img");')  # an add-on line
    assert has('baseLink.rel = "noopener noreferrer";')
    assert has("var base = storeAddress(info.dlc_of_appid);")
    assert has("fill(text.infoDlcOf, { game: info.dlc_of })")
    assert has("baseLink")
    assert has("Number.isInteger(appid) && appid > 0")  # an id that is not a whole number never becomes an address
    assert has("dlcDialog.close();", "event.target === dlcDialog")
    # the address Steam named is tried first, the fixed one only after it failed (or when none was named), and only a Valve host is accepted
    assert has("allowedImage(entry.image) ? entry.image : null, fill(HEADER_URL, { appid: String(entry.appid) }) ].filter(Boolean); image.src = covers.shift();")
    assert has("if (covers.length) {", "image.src = covers.shift();", "image.hidden = true;")


def test_the_pop_ups_take_a_games_name_from_the_name_element_not_the_first_span(client):
    """A row's label also holds the lock mark (a span with only a picture), so "the first span" reads an empty name:
    the pop-ups then list blank rows and the search matches nothing."""
    assert 'querySelector("label span")' not in FOLDERS_JS
    assert FOLDERS_JS.count('li.querySelector(".game-name").textContent.trim()') == 2  # the games pop-up and the picker's title
    assert re.search(r'<span class="game-name"[^>]*>Game 10</span>', page(client))