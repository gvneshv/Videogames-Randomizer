# Roadmap

What is decided, what is next and what is still only an idea. Written for the owner and for a future contributor or chat session; keep it short and move items out when they ship.
Order inside a section is the owner's order unless said otherwise.

## Next

1. **Landing page for logged-out visitors** (`GET /` today shows only "Log in with Steam"): option A, one scroll, chosen by the owner on 2026-12-12.
   A visitor who sees only a login button has no reason to trust it, so the page says what the site does first and shows it: a hero with a one-sentence promise and two buttons
   (the Steam login, and "See how it works"), three feature rows with the app's own screenshots (pick a game, filter the pool, wishlist), a three-step "how it works",
   and the Steam login again at the end. What the owner provides, and the rules the page keeps, are in the project's `landing-page-brief` doc.
   Constraints: no inline script or style (CSP), UI text in `data-*` attributes where a script needs it, the real login form (POST `/auth/steam/login` with the terms checkbox) stays
   one form that every login button reaches, screenshots come from a seeded demo account (never a real person's library), and the page works without JavaScript.
2. **Prices: a sale that started after the last fetch.** Today the page knows a sale's END (stored from Steam) but not a sale's START.
   Idea: when the wishlist is rendered and `games.price_fetched_at` is older than a few hours, the page asks one `GetItems` batch for the wishlist's ids
   (the same call `get_store_items` already makes, one fixed US country) and updates the rows, with a per-user cooldown so a page reload cannot hammer Steam.
   Open choices: do it on page open (fresher, but a Steam call on a page view) or from a small endpoint the page calls after it has rendered (the page never waits on Steam).
3. **Info section on the game card**: icons for the Steam store, SteamDB, PCGamingWiki and ProtonDB links, Steam review summary, PEGI, Metacritic, developer/publisher, DLC/franchise.
   Needs a probe first (what Steam actually returns, like `scripts/probe_prices.py`); no link that can be a dead end.
4. **Ukrainian UI** (`<html lang="uk">`): the animation word lists are already per language (`static/words/<lang>/`); the rest of the text is still English only.
5. **Wishlist sorting** (needs the sale data that now exists). Three toggle buttons above the wishlist, each flipping between ascending and descending on every click:
   - *Name*: A to Z, then Z to A (case-insensitive, like the list's own order).
   - *Price*: cheapest first, then dearest first, by the price shown now (`effective_price`, so an ended sale counts at its regular price). Games with no price go last in both directions.
     Inactive (disabled, with a title saying why) when no game has a price.
   - *Biggest sale*: the first click puts the most discounted games on top, the second click puts the least discounted first. Games with no running sale go last in both directions.
     Inactive when no game has a running sale. It stays usable when the other games have no prices at all, because a sale implies a price.
   Only one sort is active at a time; the choice is not saved (the list returns to its default order on reload) unless the owner asks for it.
   Sorting happens in the browser on the rows already on the page (they carry the numbers in data attributes), so it needs no request and no new rate limit.
   Disabled buttons are a deliberate exception to the "avoid disabled controls" design note, because the owner asked for inactive buttons.

## Known small things

- The odometer's digit columns have a fixed width, so the narrow digit "1" still shows a wider gap than "6" ("1 6 of 36 selected"). Zero-padding keeps a counter's width constant ("099" becomes "100") but does not narrow the column; `font-variant-numeric: tabular-nums` or a column width per digit is the next thing to try.
- Firefox and Safari are untested for the tick-box pseudo-elements, `lh` units and the SVG pattern behind the hollow animation words.
- `scripts/check.ps1` has never run in the sandbox (no PowerShell there); Docker and PgBouncer paths are untested there as well.
- `docs/animation-preview.html` is a design tool for the animations; it can be deleted once the animations are final.
