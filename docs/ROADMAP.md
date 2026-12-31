# Roadmap

What is decided, what is next and what is still only an idea. Written for the owner and for a future contributor or chat session; keep it short and move items out when they ship.
Order inside a section is the owner's order unless said otherwise.

## Next

Nothing is in progress; the owner picks from Planned.

## At the end, on purpose

Both wait until everything else is settled, so that nothing has to be redone.

1. **Landing page screenshots** (`pick.png` and the others): retaken last, once the app looks final. The page itself and its wording are done.
   Later, once the domain is known: a page description and a social preview image.
2. **Ukrainian UI** (`<html lang="uk">`) and other languages: the animation word lists are already per language (`static/words/<lang>/`); the rest of the text is still English only.
3. **First real deployment**: the production stack (Nginx with TLS and HSTS, PgBouncer, backups, log rotation) is built and has run against real uvicorn and PostgreSQL, but never on a real host. `docs/DEPLOYMENT.md` has the steps and the acceptance list.

## Planned

- **Achievement `rattle`** (the PEGI/phobia joke): the definition is the owner's to choose; see the options in the chat of 2026-12-31 (PEGI is known only for games whose card was opened, so "no 18+ game in the library" cannot be measured).
  The achievement `broke` is dropped (an empty Steam library cannot be told from a private one). Black one-colour pictures are the owner's to supply.
- **Series order** (idea, awaiting the owner's go): a game whose earlier part is owned and not completed is not offered by the randomizer.
  Needs a table of who follows whom (filled by hand with a helper script, perhaps suggested by IGDB), the pool rule, a note on the card and a way to switch it off. Not built.
- **Landing tagline font**: three script faces are in (Marck Script is the default); pick one and delete the other two.
- **Price refresh** when the wishlist page opens.

## Ideas, not decided

- Choosing the random pool by genre, single-player, controller support and so on: the data exists only for games whose card was opened, so it would need a crawl of every library game's store page (rate limited) first.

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