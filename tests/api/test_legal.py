"""The Terms of Service, the Privacy Policy and the footer that links to them (routers/legal.py, templates/tos.html, privacy.html, base.html).

Some tests here are guards, not features: they fail when the data the app stores,
the cookie it sets or the browser storage it uses changes without the privacy policy being looked at again.
A policy that is out of date is worse than none, so a red test here means "go and read templates/privacy.html".
"""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import crud
from app.db.models import Folder, FolderGame, Game, GameContentFlag, GameDetails, SteamTag, User, UserAchievement, UserAchievementStep, UserGame, UserSession, WishlistGame
from app.db.session import Base, get_db
from app.main import app
from app.routers.common import templates
from app.routers.legal import LEGAL_UPDATED

BROWSER = {"accept": "text/html"}
PROJECT_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def client():
    return TestClient(app)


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
def db_client(db):
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.clear()


def _text(client, path) -> str:
    response = client.get(path, headers=BROWSER)
    assert response.status_code == 200
    return response.text


# ---- the pages ------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("path", "title"), [("/tos", "Terms of Service"), ("/privacy", "Privacy Policy")])
def test_a_visitor_who_is_not_signed_in_can_read_both_pages(client, path, title):
    response = client.get(path, headers=BROWSER)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert f"<h1>{title}</h1>" in response.text
    assert f"Last updated: {LEGAL_UPDATED}" in response.text
    assert "content-security-policy" in response.headers  # like every other page


@pytest.mark.parametrize("path", ["/tos", "/privacy"])
def test_the_pages_keep_the_valve_disclaimer(client, path):
    assert "not affiliated with, endorsed by, or sponsored by Valve Corporation" in _text(client, path)


def test_the_pages_link_to_each_other(client):
    assert 'href="/privacy' in _text(client, "/tos")
    assert 'href="/tos"' in _text(client, "/privacy")


@pytest.mark.parametrize("path", ["/tos", "/privacy"])
def test_every_contents_link_points_at_a_heading_that_exists(client, path):
    html = _text(client, path)
    targets = re.findall(r'<li><a href="#([a-z-]+)">', html)
    assert len(targets) >= 10
    for target in targets:
        assert f'id="{target}"' in html, f"the contents list links to #{target}, which does not exist"


@pytest.mark.parametrize("path", ["/tos", "/privacy"])
def test_the_contact_address_is_shown_when_configured(client, path):
    assert '<a href="mailto:privacy@example.test">privacy@example.test</a>' in _text(client, path)


@pytest.mark.parametrize("path", ["/tos", "/privacy"])
def test_without_an_address_the_pages_say_where_to_look_instead_of_leaving_a_hole(client, path, monkeypatch):
    monkeypatch.setitem(templates.env.globals, "contact_email", "")

    html = _text(client, path)

    assert "mailto:" not in html
    assert "contact details on" in html and "https://github.com/gvneshv" in html
    assert "do not post private details" in html


def test_a_page_that_is_not_there_is_still_the_themed_404(client):
    assert client.get("/terms", headers=BROWSER).status_code == 404


# ---- the footer -----------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/", "/tos", "/privacy", "/no-such-page"])
def test_every_page_has_the_footer_with_both_links_opening_in_a_new_tab(client, path):
    html = client.get(path, headers=BROWSER).text

    assert '<footer class="panel site-footer">' in html
    for href, label in (("/tos", "Terms of Service"), ("/privacy", "Privacy Policy")):
        assert f'<a href="{href}" target="_blank" rel="noopener">{label}<span class="visually-hidden"> (opens in a new tab)</span></a>' in html
    assert "Videogames Randomizer &copy; 2026" in html
    assert "<span>Beta</span>" in html


def test_the_author_link_in_the_footer_opens_safely(client):
    assert '<a href="https://github.com/gvneshv" target="_blank" rel="noopener">gvneshv' in _text(client, "/")


def test_clearing_the_release_stage_removes_it_and_its_separator(client, monkeypatch):
    with_stage = _text(client, "/")
    monkeypatch.setitem(templates.env.globals, "release_stage", "")

    without = _text(client, "/")

    assert "Beta" in with_stage and "Beta" not in without
    assert with_stage.count('class="site-footer-sep"') == 4 and without.count('class="site-footer-sep"') == 3


def test_the_footer_links_do_not_trigger_the_unsaved_changes_dialog():
    """library.js intercepts link clicks, but leaves target="_blank" alone; the footer relies on that."""
    script = (PROJECT_ROOT / "app" / "static" / "js" / "library.js").read_text(encoding="utf-8")
    assert 'link.target === "_blank"' in script


def test_the_legal_pages_do_not_show_the_account_id_even_to_its_owner(db, db_client, login_as):
    crud.get_or_create_user(db, "1")
    crud.ensure_account_id(db, "1")
    login_as(db_client, "1")

    for path in ("/tos", "/privacy"):
        assert "account-id" not in _text(db_client, path)


# ---- guards: the policy has to follow the data ----------------------------------------------------------------------------------------

# What the app stores per user today, and the privacy policy's table (section 3) that accounts for it.
# Adding, renaming or removing a column fails this test on purpose: update templates/privacy.html first, then this set.
EXPECTED_USER_COLUMNS = {"steamid", "created_at", "persona_name", "last_synced_at", "account_id_encrypted", "last_seen", "use_wallpaper", "terms_accepted_at", "wishlist_fetched_at", "promises_kept", "promises_broken", "cooldown_hits"}
EXPECTED_ACHIEVEMENT_COLUMNS = {"steamid", "key", "tier", "earned_at", "seen_at"}
EXPECTED_ACHIEVEMENT_STEP_COLUMNS = {"steamid", "key", "tier", "earned_at"}
EXPECTED_USER_GAME_COLUMNS = {"steamid", "appid", "included_in_random", "completed", "hidden", "locked_at", "kept_at", "added_at"}
EXPECTED_SESSION_COLUMNS = {"id", "steamid", "created_at", "last_used", "device"}
EXPECTED_FOLDER_COLUMNS = {"id", "steamid", "name", "created_at"}
EXPECTED_FOLDER_GAME_COLUMNS = {"folder_id", "appid", "steamid", "added_at"}
EXPECTED_WISHLIST_COLUMNS = {"steamid", "appid", "priority", "date_added", "included_in_pick"}
EXPECTED_GAME_COLUMNS = {"appid", "name", "price_usd_cents", "price_fetched_at", "price_original_usd_cents", "price_discount_pct", "price_discount_ends_at"}  # shared by everyone, holds nothing personal
EXPECTED_GAME_DETAILS_COLUMNS = {"appid", "short_description", "release_date", "windows", "mac", "linux", "deck_category", "protondb_tier", "screenshots", "cover_paths", "info", "tag_ids", "fetched_at"}  # shared, nothing personal
EXPECTED_GAME_CONTENT_FLAG_COLUMNS = {"appid", "topic_id", "yes", "no", "ddd_item_id", "fetched_at"}  # shared, vote counts only, nothing personal
EXPECTED_STEAM_TAG_COLUMNS = {"tagid", "name"}  # shared, nothing personal


def test_the_columns_the_policy_describes_are_the_columns_that_exist():
    assert {c.name for c in User.__table__.columns} == EXPECTED_USER_COLUMNS, "users changed: update the 'What we collect' table in templates/privacy.html"
    assert {c.name for c in UserAchievement.__table__.columns} == EXPECTED_ACHIEVEMENT_COLUMNS, "user_achievements changed: update the 'Your achievements' row in templates/privacy.html"
    assert {c.name for c in UserAchievementStep.__table__.columns} == EXPECTED_ACHIEVEMENT_STEP_COLUMNS, "user_achievement_steps changed: update the 'Your achievements' row in templates/privacy.html"
    assert {c.name for c in UserGame.__table__.columns} == EXPECTED_USER_GAME_COLUMNS, "user_games changed: update templates/privacy.html"
    assert {c.name for c in UserSession.__table__.columns} == EXPECTED_SESSION_COLUMNS, "user_sessions changed: update the 'signed-in devices' row in templates/privacy.html"
    assert {c.name for c in Folder.__table__.columns} == EXPECTED_FOLDER_COLUMNS, "folders changed: update the 'Your folders' row in templates/privacy.html"
    assert {c.name for c in FolderGame.__table__.columns} == EXPECTED_FOLDER_GAME_COLUMNS, "folder_games changed: update the 'Your folders' row in templates/privacy.html"
    assert {c.name for c in WishlistGame.__table__.columns} == EXPECTED_WISHLIST_COLUMNS, "wishlist_games changed: update the 'Your wishlist' row in templates/privacy.html"
    assert {c.name for c in Game.__table__.columns} == EXPECTED_GAME_COLUMNS, "games changed: it is described as holding nothing personal; check that is still true"
    assert {c.name for c in GameDetails.__table__.columns} == EXPECTED_GAME_DETAILS_COLUMNS, "game_details changed: update the 'Game details' row in templates/privacy.html (it must stay free of personal data)"
    assert {c.name for c in GameContentFlag.__table__.columns} == EXPECTED_GAME_CONTENT_FLAG_COLUMNS, "game_content_flags changed: update the 'Content warnings' row in templates/privacy.html (it must stay free of personal data)"
    assert {c.name for c in SteamTag.__table__.columns} == EXPECTED_STEAM_TAG_COLUMNS, "steam_tags changed: it is shared and must stay free of personal data"
    expected_tables = {"users", "games", "user_games", "user_sessions", "user_achievements", "user_achievement_steps", "folders", "folder_games", "wishlist_games", "game_details", "game_content_flags", "steam_tags"}
    assert {t.name for t in Base.metadata.sorted_tables} == expected_tables, "a new table: add it to templates/privacy.html"


def test_the_policy_names_what_each_stored_thing_is(client):
    html = _text(client, "/privacy")
    for phrase in (
        "SteamID",
        "Steam display name",
        "Your game library",
        "Your choices on each game",
        "Your folders",
        "Your wishlist",
        "Account ID",
        "Technical account details",
        "IP address",
    ):
        assert phrase in html, f"templates/privacy.html no longer mentions: {phrase}"


def test_the_policy_describes_the_signed_in_devices_as_live_and_no_longer_as_planned(client):
    html = _text(client, "/privacy")
    assert "Your signed-in devices" in html and "Signed-in devices:" in html
    assert "at most 20" in html  # the figure the code enforces
    assert "A list of the devices where you are signed in" not in html  # it left the planned list when it went live


def test_the_policy_figure_for_folders_is_the_one_the_code_enforces(client):
    from app.config import settings

    assert settings.max_folders_per_user == 20
    assert "At most 20 folders per person" in _text(client, "/privacy")


def test_the_policy_figure_for_the_wishlist_is_the_one_the_code_enforces(client):
    from app.config import settings

    assert settings.max_wishlist_per_user == 1000
    assert "At most 1000 games per person" in _text(client, "/privacy")


def test_the_policy_says_the_wishlist_is_a_copy_that_hiding_does_not_change(client):
    html = _text(client, "/privacy")
    assert "each fetch replaces it with what Steam lists at that moment" in html
    assert "Hiding a game in your library does not change it" in html


def test_the_policy_figure_for_devices_is_the_one_the_code_enforces():
    assert crud.MAX_SESSIONS_PER_USER == 20


def test_the_policy_states_the_inactivity_period_and_notice_the_purge_command_uses(client):
    """The figures in section 7 are the ones app/account/purge_inactive.py enforces; changing one without the other fails here."""
    from app.account import purge_inactive

    assert purge_inactive.INACTIVE_AFTER_DAYS == 365 and purge_inactive.NOTICE_DAYS == 30
    html = _text(client, "/privacy")
    assert "has not been used for 12 months" in html
    assert "at least 30 days in advance" in html
    assert "This is not in effect yet" in html  # remove this phrase, and this test line, in the same change that switches the purge on
    assert "the day you last used the service" in html


def test_the_policy_does_not_publish_the_rate_limit_window(client):
    """Not a secret (the limits are an obstacle, not a lock), but there is no reason to hand an attacker the exact window either."""
    html = _text(client, "/privacy")
    assert "about a minute" not in html and "per minute" not in html
    assert "briefly, in memory only" in html


def test_the_policy_says_what_a_copy_of_your_data_looks_like(client):
    html = _text(client, "/privacy")
    assert "ZIP file" in html and "JSON" in html and "CSV" in html and "Excel" in html
    assert "do not store it in the service" in html  # the address typed for a mailed copy is used once and not kept


def test_the_policy_lists_the_session_cookie_by_its_real_name_and_flags(db, db_client, login_as):
    crud.get_or_create_user(db, "1")
    login_as(db_client, "1")
    cookies = [h for h in db_client.get("/", headers=BROWSER).headers.get_list("set-cookie") if not h.startswith("session=null")]
    names = {h.split("=", 1)[0] for h in cookies}
    assert names == {"session"}, f"the app sets a cookie the policy does not list: {names}"
    assert "httponly" in cookies[0].lower() and "samesite=lax" in cookies[0].lower()

    html = _text(db_client, "/privacy")
    assert "<code>session</code>" in html
    assert "cannot be read by scripts" in html  # the HttpOnly flag asserted just above
    assert "30 days after your last visit" in html  # SESSION_MAX_AGE_SECONDS default, see test_environment


def test_the_policy_lists_every_browser_storage_key_the_scripts_use(client):
    html = _text(client, "/privacy")
    keys = set()
    for script in (PROJECT_ROOT / "app" / "static" / "js").glob("*.js"):
        source = script.read_text(encoding="utf-8")
        keys |= set(re.findall(r'(?:THEME_KEY|UNLOCK_KEY|[A-Z_]+_KEY)\s*=\s*"([^"]+)"', source))
        keys |= set(re.findall(r'(?:localStorage|sessionStorage)\.(?:get|set|remove)Item\(\s*"([^"]+)"', source))
    assert keys == {"theme", "unlockedThemes", "libraryWidth", "konamiPending"}, f"scripts use storage keys the policy does not list: {keys}"
    for key in keys:
        assert f"<code>{key}</code>" in html


def test_the_scripts_set_no_cookies_and_load_nothing_from_other_sites():
    """The policy says there are no tracking cookies and no third-party scripts."""
    for script in (PROJECT_ROOT / "app" / "static" / "js").glob("*.js"):
        assert "document.cookie" not in script.read_text(encoding="utf-8"), script.name
    for template in (PROJECT_ROOT / "app" / "templates").glob("*.html"):
        source = re.sub(r"\{#.*?#\}", "", template.read_text(encoding="utf-8"), flags=re.DOTALL)
        for tag in re.findall(r"<(?:script|link|img|iframe)\b[^>]*>", source):
            assert not re.search(r'(?:src|href)\s*=\s*"(?:https?:)?//', tag), f"{template.name} loads something from another site: {tag}"


# ---- the terms carry the licence's restrictions, and the third-party credits -----------------------------------------------------------

def test_the_terms_repeat_the_licence_restrictions_for_people_who_never_see_the_licence(client):
    text = _text(client, "/tos")

    assert "may not copy the service's code, imitate its logic or design, or use it to make a profit" in text
    assert "Copy, mirror or republish the service's code" in text
    assert "to make money" in text and "without our written agreement" in text


def test_the_terms_credit_and_disclaim_the_content_warning_source(client):
    text = _text(client, "/tos")

    assert 'href="https://www.doesthedogdie.com"' in text
    assert "never a promise that a game is free of something" in text


def test_the_privacy_policy_names_the_third_party_game_data(client):
    text = _text(client, "/privacy")

    assert "DoesTheDogDie.com and ProtonDB." in text
    assert "never by your browser" in text
    assert "only requested when you press the check button" in text and "30 days at most" in text
    assert "Content warnings (for each game" in text and "Copies older than 30 days are deleted" in text
    assert "cdn.cloudflare.steamstatic.com" in text and "shared.akamai.steamstatic.com" in text  # the two hosts the CSP allows
    assert "Game details (each game's description" in text
