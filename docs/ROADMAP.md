# Roadmap

What is decided, what is next and what is still only an idea. Written for the owner and for a future contributor or chat session; keep it short and move items out when they ship.
Order inside a section is the owner's order unless said otherwise.

## Next

1. **Landing page: the owner's parts** (the page itself is built: `templates/landing.html`).
   Still to come: the owner's own wording for the hero sentence, and a new `pick.png` once the game card is finished (item 3).
   Later, once the domain is known: a page description and a social preview image.
2. **Prices: a sale that started after the last fetch.** Today the page knows a sale's END (stored from Steam) but not a sale's START.
   Idea: when the wishlist is rendered and `games.price_fetched_at` is older than a few hours, the page asks one `GetItems` batch for the wishlist's ids
   (the same call `get_store_items` already makes, one fixed US country) and updates the rows, with a per-user cooldown so a page reload cannot hammer Steam.
   Open choices: do it on page open (fresher, but a Steam call on a page view) or from a small endpoint the page calls after it has rendered (the page never waits on Steam).
3. **Info section on the game card**: icons for the Steam store, SteamDB, PCGamingWiki and ProtonDB links, Steam review summary, PEGI, Metacritic, developer/publisher, DLC/franchise.
   Needs a probe first (what Steam actually returns, like `scripts/probe_prices.py`); no link that can be a dead end.
4. **Ukrainian UI** (`<html lang="uk">`): the animation word lists are already per language (`static/words/<lang>/`); the rest of the text is still English only.

## Known small things

- The odometer's digit columns have a fixed width, so the narrow digit "1" still shows a wider gap than "6" ("1 6 of 36 selected"). Zero-padding keeps a counter's width constant ("099" becomes "100") but does not narrow the column; `font-variant-numeric: tabular-nums` or a column width per digit is the next thing to try.
- Firefox and Safari are untested for the tick-box pseudo-elements, `lh` units and the SVG pattern behind the hollow animation words.
- `scripts/check.ps1` has never run in the sandbox (no PowerShell there); Docker and PgBouncer paths are untested there as well.
- `docs/animation-preview.html` is a design tool for the animations; it can be deleted once the animations are final.