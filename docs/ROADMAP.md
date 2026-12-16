# Roadmap

What is decided, what is next and what is still only an idea. Written for the owner and for a future contributor or chat session; keep it short and move items out when they ship.
Order inside a section is the owner's order unless said otherwise.

## Next

1. **Landing page: the owner's parts** (the page itself is built: `templates/landing.html`).
   Still to come: the owner's own wording for the hero sentence, and a new `pick.png` now that the game card has its info section.
   Later, once the domain is known: a page description and a social preview image.
2. **"Lock me in"** (designed with the owner, not built): lock a randomly picked game from its card; while locked games are not completed the randomizer refuses and names them;
   locked games sit on top of the library with a lock; completing one counts as a kept promise. Open choices are listed in the last chat's answer (limit of locked games, a way to give up).
3. **Ukrainian UI** (`<html lang="uk">`): the animation word lists are already per language (`static/words/<lang>/`); the rest of the text is still English only.

## Known small things

- A game whose `appdetails` keeps refusing, and that is saved with a DLC count but no names, is re-fetched at every card opening (`_lacks_dlc_names`) instead of once a week.
- The card's PCGamingWiki link can lead to a page that does not exist: the site refused the probe's requests (403), so the server cannot check first.
- The game card's info section has only met recorded answers: how often `appdetails` refuses (its rate limit is undocumented) and whether our `GetItems` request
  returns `categories` without a flag of its own are unconfirmed. Both show as missing rows or greyed player badges, never as an error.
- Firefox and Safari are untested for the tick-box pseudo-elements, `lh` units, the counters' `overflow-y: clip` and the SVG pattern behind the hollow animation words.
- `scripts/check.ps1` has never run in the sandbox (no PowerShell there); Docker and PgBouncer paths are untested there as well.
- `docs/animation-preview.html` is a design tool for the animations; it can be deleted once the animations are final.