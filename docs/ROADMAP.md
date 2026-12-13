# Roadmap

What is decided, what is next and what is still only an idea. Written for the owner and for a future contributor or chat session; keep it short and move items out when they ship.
Order inside a section is the owner's order unless said otherwise.

## Next

1. **Landing page: the owner's parts** (the page itself is built: `templates/landing.html`).
   Still to come: the owner's own wording for the hero sentence, and a new `pick.png` once the game card is finished (item 2).
   Later, once the domain is known: a page description and a social preview image.
2. **Info section on the game card**: icons for the Steam store, SteamDB, PCGamingWiki and ProtonDB links, Steam review summary, PEGI, Metacritic, developer/publisher, DLC/franchise.
   No link that can be a dead end.
   Probe first: `scripts/probe_game_info.py` asks what Steam and PCGamingWiki really answer; the design follows from its output.
3. **Ukrainian UI** (`<html lang="uk">`): the animation word lists are already per language (`static/words/<lang>/`); the rest of the text is still English only.

## Known small things

- Firefox and Safari are untested for the tick-box pseudo-elements, `lh` units, the counters' `overflow-y: clip` and the SVG pattern behind the hollow animation words.
- `scripts/check.ps1` has never run in the sandbox (no PowerShell there); Docker and PgBouncer paths are untested there as well.
- `docs/animation-preview.html` is a design tool for the animations; it can be deleted once the animations are final.