# Roadmap

What is decided, what is next and what is still only an idea. Written for the owner and for a future contributor or chat session; keep it short and move items out when they ship.
Order inside a section is the owner's order unless said otherwise.

## Next

1. **Landing page for logged-out visitors** (`GET /` today shows only "Log in with Steam").
   A visitor who sees only a login button has no reason to trust it, so the page has to say what the site does first and show it.
   Not designed yet; three layouts were sketched in chat for the owner to pick from (see "Landing page options" below).
   Constraints that hold for every option: no inline script or style (CSP), UI text in `data-*` attributes where a script needs it, the real Steam login button
   lives in one place only (the POST `/auth/steam/login` form with the terms checkbox, which must stay on the page that submits it), screenshots are the app's own
   (a seeded demo account, not a real person's library), and the page works without JavaScript.
2. **Prices: a sale that started after the last fetch.** Today the page knows a sale's END (stored from Steam) but not a sale's START.
   Idea: when the wishlist is rendered and `games.price_fetched_at` is older than a few hours, the page asks one `GetItems` batch for the wishlist's ids
   (the same call `get_store_items` already makes, one fixed US country) and updates the rows, with a per-user cooldown so a page reload cannot hammer Steam.
   Open choices: do it on page open (fresher, but a Steam call on a page view) or from a small endpoint the page calls after it has rendered (the page never waits on Steam).
3. **Info section on the game card**: icons for the Steam store, SteamDB, PCGamingWiki and ProtonDB links, Steam review summary, PEGI, Metacritic, developer/publisher, DLC/franchise.
   Needs a probe first (what Steam actually returns, like `scripts/probe_prices.py`); no link that can be a dead end.
4. **Ukrainian UI** (`<html lang="uk">`): the animation word lists are already per language (`static/words/<lang>/`); the rest of the text is still English only.

## Known small things

- At 320px wide a long game name gets about 70px next to the buttons and breaks inside a word; putting the buttons on a second line was offered and not decided.
- The odometer's digit columns have a fixed width, so a narrow digit such as "1" shows a wider gap than "6" ("1 6 of 36 selected").
- A change from 99 to 100 is written at once, not rolled.
- Firefox and Safari are untested for the tick-box pseudo-elements, `lh` units and the SVG pattern behind the hollow animation words.
- `scripts/check.ps1` has never run in the sandbox (no PowerShell there); Docker and PgBouncer paths are untested there as well.
- `docs/animation-preview.html` is a design tool for the animations; it can be deleted once the animations are final.

## Landing page options (sketched in chat)

- **A. One scroll**: hero (one sentence + two buttons: "Log in with Steam" and "See how it works"), three feature rows with screenshots, a short "how it works" in three steps, final login call-to-action.
- **B. Live demo first**: the hero IS a read-only demo of the library and the "Pick a game for me" button with sample games, so the visitor presses the button before logging in.
- **C. Minimal**: a headline, a looping silent animation of a pick, three short bullets, one button. Fastest to build, least convincing.
