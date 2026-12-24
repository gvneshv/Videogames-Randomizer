# Roadmap

What is decided, what is next and what is still only an idea. Written for the owner and for a future contributor or chat session; keep it short and move items out when they ship.
Order inside a section is the owner's order unless said otherwise.

## Next

1. **Landing page: the owner's parts** (the page itself is built: `templates/landing.html`).
   Still to come: the owner's own wording for the hero sentence, and a new `pick.png` now that the game card has its info section.
   Later, once the domain is known: a page description and a social preview image.
2. **Ukrainian UI** (`<html lang="uk">`): the animation word lists are already per language (`static/words/<lang>/`); the rest of the text is still English only.

## Planned

- **Achievements** (design in the owner's project notes): permanent, tiered, shown only once earned, with a notice when a new tier is reached.
  Needs a table for earned achievements, a counter of cooldown hits, and a privacy-policy and export update. Not built.
- **Landing tagline fonts**: try a script or brush face for `.landing-tagline` (candidates under the SIL OFL), self-hosted like the others.
- **Counters**: the library counters' digits should sit on one baseline and the first counter's pixel digits should be clearer.
- **Price refresh** when the wishlist page opens.

## Known small things


- "Lock me in" is limited to ONE game for now (`crud.MAX_LOCKED_GAMES`); the owner plans 3 after testing. Not decided yet: whether un-completing a kept game and locking it again may farm the "kept" tally
  (it can today), and whether the wishlist's pick should ever lock (it does not: a game that is not owned cannot be completed).

- A game whose `appdetails` keeps refusing, and that is saved with a DLC count but no names, is re-fetched at every card opening (`_lacks_dlc_names`) instead of once a week.
- Metacritic scores of other devices are not available from Steam; only the PC score is shown (marked "PC").
- The card's PCGamingWiki link can lead to a page that does not exist: the site refused the probe's requests (403), so the server cannot check first.
- The game card's info section has only met recorded answers: how often `appdetails` refuses (its rate limit is undocumented) and whether our `GetItems` request
  returns `categories` without a flag of its own are unconfirmed. Both show as missing rows or greyed player badges, never as an error.
- Firefox and Safari are untested for the tick-box pseudo-elements, `lh` units, the counters' `overflow-y: clip` and the SVG pattern behind the hollow animation words.
- `scripts/check.ps1` has never run in the sandbox (no PowerShell there); Docker and PgBouncer paths are untested there as well.
- `docs/animation-preview.html` is a design tool for the animations; it can be deleted once the animations are final.
