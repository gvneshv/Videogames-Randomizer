"""Per-client rate limits (SlowAPI), applied as decorators on the few routes that cost us something.

What it is for: a person or script pressing a button in a loop must not be able to make us call Steam, write to the database or burn CPU without bound.
What it is not: a replacement for Nginx's `limit_req` (the coarse front line, docs/ARCHITECTURE.md section 10, item 5), and not a login check.

Three facts decide how far to trust these numbers:

- **The counters live in this worker process's memory** (SlowAPI's default).
  With N workers a limit of 10/minute is really up to 10 x N per minute, and a restart empties the counters.
  That is fine for "stop the loop", which is the goal here.
  It is not an exact quota; exact per-user limits across workers would need a shared store such as Redis (docs/ARCHITECTURE.md, section 5, item 7).
- **The client is identified by IP address**, taken from `request.client.host`.
  Behind Nginx that is Nginx's own address unless uvicorn runs with `--proxy-headers --forwarded-allow-ips <the Nginx address>`,
  which makes uvicorn replace it with the real client from `X-Forwarded-For`.
  Do that, and trust ONLY the proxy's address:
  with `*`, or with the app port reachable from the internet, anyone can send their own `X-Forwarded-For` and pick a fresh bucket on every request.
  Without it, everybody shares one bucket and the first busy minute locks everyone out.
  Uvicorn's default already trusts 127.0.0.1, so local development needs nothing.
- **People behind one address share a bucket** (a university, an office, mobile carriers' NAT).
  The numbers below are deliberately generous for that reason: a person using the site normally never gets near them.

To limit a route:
put `@limiter.limit(...)` BELOW the `@router.<method>(...)` line, and give the function a `request: Request` parameter, which SlowAPI needs to find the client.
Above the route decorator it still runs, but the route has already been registered without the limit, so nothing is limited and nothing complains.
tests/api/test_ratelimit.py fails in that case, which is the reason every limited route has a test there.

SlowAPI itself reads `RATELIMIT_ENABLED` (and a few other `RATELIMIT_*` keys) from the environment or `.env`.
`RATELIMIT_ENABLED=false` is how a load test switches the limiter off (docs/ARCHITECTURE.md, section 10, item 10); never leave it set in production.
tests/conftest.py pins it to `true`, so a leftover value in a developer's shell cannot silently disable the tests below.
"""

from slowapi import Limiter
from slowapi.util import get_remote_address

# Starting the Steam sign-in, and the callback Steam sends the browser back to.
# The callback matters more than it looks: every request to it makes our server call Steam to check the assertion, so it is an outbound-traffic amplifier.
AUTH_LIMIT = "10/minute"

# "Fetch my games" already has a per-user 10-minute cooldown (`claim_sync`).
# This limit sits in front of it, so that a flood of presses does not even reach the database write that claims the cooldown.
REFRESH_LIMIT = "5/minute"

# "Apply" in the library checklist: one request per press, whatever the number of ticked games.
# Cheap (a single UPDATE), but nobody applies changes more than a few times a minute,
# and the fetch() has to be told "no" somewhere too: library.js shows a dialog on 429.
INCLUSION_LIMIT = "30/minute"

# "Hide" in the library list and "Unhide" in the settings: one cheap UPDATE per press, like Apply, so the same ceiling.
HIDDEN_LIMIT = "30/minute"

# The "Completed" toggle on a library row: the same single cheap UPDATE per press.
COMPLETED_LIMIT = "30/minute"

# "Lock me in" and "Break my promise" on the game card: one small UPDATE per press, like the other toggles.
LOCK_LIMIT = "30/minute"

# The page asks for the person's achievements when it loads and after each change it makes (a few small counts and at most one write),
# and tells the server which notices it showed.
# Every change the page makes can be followed by one such request, and changes are limited to 30 a minute each, so this sits above them.
ACHIEVEMENTS_LIMIT = "90/minute"

# The Konami code claim: a person enters the code once, ever (it is remembered), so this only has to stop a script.
KONAMI_LIMIT = "5/minute"

# Making, renaming and deleting folders, and putting games in and out of them: each press is one or two small statements, so the same ceiling as the other toggles.
FOLDERS_LIMIT = "30/minute"

# Opening a game's card: a cache hit is one read, a miss makes two small outbound calls (Steam, ProtonDB) for a game the person owns, so a generous ceiling.
DETAILS_LIMIT = "60/minute"

# The card's "check for spiders and snakes" button.
# A stored answer is a cheap read, a miss makes up to three calls to DoesTheDogDie,
# whose free tier is 30 a minute for the whole server (app/doesthedogdie/client.py keeps its own cap under that), so one address gets a small ceiling of its own.
CONTENT_FLAGS_LIMIT = "10/minute"

# The "Bought" button: a press can make a call to Steam (it fetches the library when the game is not in it yet), so the same ceiling as "Fetch my games".
# The real rule is the per-person cooldown (Settings.sync_cooldown_seconds, shared with "Fetch my games").
# The price refresh on page open has the same ceiling; its real rule is the age of each stored price (crud.claim_stale_prices).
WISHLIST_FETCH_LIMIT = "5/minute"

# Everything else on the wishlist panel: the ticks and "Next I'm buying".
# Cheap statements, so the same ceiling as the other toggles.
WISHLIST_LIMIT = "30/minute"

# Cheap, but it reads the user's whole library.
# Nobody legitimately presses "Pick a random game" more often than every couple of seconds.
RANDOMIZE_LIMIT = "30/minute"

# "Delete my account" is the one irreversible button.
# The typed confirmation word already guards against a slip; this stops a script holding a stolen cookie from trying in a loop.
# A person deletes their account once, so 5 an hour is far more than any honest use needs.
DELETE_ACCOUNT_LIMIT = "5/hour"

# Making a wallpaper downloads up to ~150 cover images from Valve's servers and renders for a second or two, so it is the most expensive button on the site.
# The real rule, one wallpaper a day per person, is in routers/wallpaper.py (it counts successes, per account). This per-address limit is the backstop for
# what that rule cannot see: failed tries, which make no wallpaper but still download covers, and scripts that stop a script from using us to hammer Valve's content network.
WALLPAPER_LIMIT = "6/hour"

limiter = Limiter(key_func=get_remote_address)
