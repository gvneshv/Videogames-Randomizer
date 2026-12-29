# Roadmap

What is decided, what is next and what is still only an idea. Written for the owner and for a future contributor or chat session; keep it short and move items out when they ship.
Order inside a section is the owner's order unless said otherwise.

## Next

1. **Landing page: the owner's parts** (the page itself is built: `templates/landing.html`).
   Still to come: the owner's own wording for the hero sentence, and a new `pick.png` now that the game card has its info section.
   Later, once the domain is known: a page description and a social preview image.
2. **Ukrainian UI** (`<html lang="uk">`): the animation word lists are already per language (`static/words/<lang>/`); the rest of the text is still English only.

## Planned

- **Achievements still to add:** `rattle` (the PEGI/phobia joke) and `broke`: "broke" needs to tell an empty Steam library from a private one, and `GetOwnedGames` answers the same empty list for both, so it stays out until that can be told apart.
  Black one-colour pictures for them are the owner's to supply; `nes.png` is a stopgap derived from the coloured icon and should be replaced by a real black one.
- **Landing tagline font**: three script faces are in (Marck Script is the default); pick one and delete the other two.
- **Price refresh** when the wishlist page opens.

## Known small things


- "Lock me in" is limited to ONE game for now (`crud.MAX_LOCKED_GAMES`); the owner plans 3 after testing. Not decided yet: whether un-completing a kept game and locking it again may farm the "kept" tally
  (it can today), and whether the wishlist's pick should ever lock (it does not: a game that is not owned cannot be completed).

- A game whose `appdetails` keeps refusing, and that is saved with a DLC count but no names, is re-fetched at every card opening (`_lacks_dlc_names`) instead of once a week.
- Achievements are worked out when the page asks (on load and after a change), not at the moment a counter moves: a count that crosses a step and falls back between two reads is never noticed.
  The Konami badge is a claim from the browser (nothing on the server can see the keys); it is a joke badge, so that is accepted.
- Metacritic scores of other devices are not available from Steam; only the PC score is shown (marked "PC").
- The card's PCGamingWiki link can lead to a page that does not exist: the site refused the probe's requests (403), so the server cannot check first.
- The game card's info section has only met recorded answers: how often `appdetails` refuses (its rate limit is undocumented) and whether our `GetItems` request
  returns `categories` without a flag of its own are unconfirmed. Both show as missing rows or greyed player badges, never as an error.
- Firefox and Safari are untested for the tick-box pseudo-elements, `lh` units, the counters' `overflow-y: clip` and the SVG pattern behind the hollow animation words.
- `scripts/check.ps1` has never run in the sandbox (no PowerShell there); Docker and PgBouncer paths are untested there as well.
- `docs/animation-preview.html` is a design tool for the animations; it can be deleted once the animations are final.