# Roadmap

What is decided, what is next and what is still only an idea. Written for the owner and for a future contributor or chat session; keep it short and move items out when they ship.
Order inside a section is the owner's order unless said otherwise.

## Next, in the owner's order

1. **Achievement `rattle`** (the PEGI/phobia joke), decided meaning: "completed a game rated PEGI 3 or 7". PEGI is known only for games whose card was opened, so the rating is fetched when a game is completed (best effort),
   and like every achievement it stays once earned. The achievement `broke` is dropped (an empty Steam library cannot be told from a private one). The black one-colour picture is the owner's to supply.
2. **Price refresh** when the wishlist page opens.
3. **Landing tagline font**: Marck Script stays; delete the other two script faces (Great Vibes, Rampart One: files, `@font-face`, `font-src` if listed, `NOTICE`, the OFL texts, tests that pin fonts).

## At the end, on purpose

The owner's part first (landing screenshots), then in this order. Each waits until everything before it is settled, so that nothing has to be redone.

1. **Landing page screenshots** (`pick.png` and the others): retaken by the owner once the app looks final. The page itself and its wording are done.
   Later, once the domain is known: a page description and a social preview image.
2. **Ukrainian UI** (`<html lang="uk">`) and other languages: the animation word lists are already per language (`static/words/<lang>/`); the rest of the text is still English only.
3. **First real deployment**: the production stack (Nginx with TLS and HSTS, PgBouncer, backups, log rotation) is built and has run against real uvicorn and PostgreSQL, but never on a real host. `docs/DEPLOYMENT.md` has the steps and the acceptance list.

## Ideas, not decided

- **Series order, postponed (maybe dropped).** The idea: never offer part 2 while part 1 is owned and not completed. The owner's second thought: many people do not own, or do not want, the earlier parts (a game received as a gift, say),
  so any rule that blocks a game would be wrong for them. No API says "needs the previous part" (IGDB, RAWG and Steam franchise data only say "same series"), so it would also need hand-kept links. If it ever returns,
  the safest form is a NOTE on the card ("part of a series; an earlier part is in your library") and never a block, perhaps with the links kept by hand and a daily e-mail about new franchises.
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