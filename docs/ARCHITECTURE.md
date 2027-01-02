# Architecture and multi-user behavior

How the app works when many people use it at once, what is stored where, and what to do before launch.
Numbers marked **(measured)** come from timing the real code in a development sandbox (SQLite in memory,
no network, one core). They are rough data points, not a capacity guarantee - **load-test the deployed
setup before launch**. Numbers marked **(estimate)** are reasoning, not measurements. Statements about
Steam's rate limits and terms are from memory and **must be verified** against Valve's current documentation.

## 1. In one paragraph

There are no accounts in the usual sense. "Logging in" means Steam vouches for a SteamID64 and we put that
ID in a signed cookie. Every request carries the cookie, the server reads the SteamID from it, and every
database query is filtered by that SteamID. Nothing about a user lives in server memory between requests, so
any number of users behave identically and any number of server processes can serve them. The things that
limit scale are not authentication - they are (a) writing big libraries to the database, (b) Steam's rate
limits, (c) SQLite's single writer, and (d) heavy jobs such as wallpaper generation.

## 2. How login works

1. The user ticks "I accept the Terms of Service and the Privacy Policy" and clicks "Sign in through Steam" -> `POST /auth/steam/login` (it refuses without the box,
   and remembers the box in the signed cookie, because the callback needs it too) redirects the browser to Steam's OpenID
   page with our callback URL (`APP_BASE_URL` + `/auth/steam/callback`) as `return_to`.
2. The user is (usually) already logged in to Steam in that browser, so Steam just asks them to confirm and
   redirects back to our callback with a signed assertion in the query string.
3. Our server calls Steam directly ("check_authentication") to confirm the assertion is genuine, **and checks that
   the assertion was issued for our own callback** (see the security note below), then reads the SteamID64 from
   `claimed_id`. The first acceptance is stored (`users.terms_accepted_at`, never overwritten); an account that predates the box stays NULL until its next sign-in.
4. We create the `users` row if it is new and set the session cookie: Starlette's `SessionMiddleware` stores
   `{"steamid": ..., "sid": <this sign-in's id>}` in a cookie **signed** (not encrypted) with `SESSION_SECRET_KEY`.
   The only server-side session state is one small `user_sessions` row per sign-in (the id, when it started, when it was last used, a short browser label).

What an "account" is: a row in `users` keyed by SteamID64. We never see a Steam password and never store tokens.

**Consequences (pros)**: no passwords, resets, e-mail, 2FA or JWT handling; any worker can serve any user; Steam does the identity work.
The `user_sessions` table is small (at most 20 rows per person, see below) and is read in the same query as the user (a join), so it adds no round trip.

**Consequences (cons / things to manage)**:

- **`SESSION_SECRET_KEY` is the master key.** Anyone who has it can forge a cookie for any SteamID. Keep it out of git
  and logs; rotating it logs everyone out.
- **Revoking sessions: the `user_sessions` rows.** A signature alone can't be revoked, so the cookie also carries the id of its own sign-in row (`sid`),
  and `routers/common.py: current_steamid` accepts it only while a `user_sessions` row with that id exists and belongs to that user: one query per request (`crud.get_session_state`, a join; not measurable against the run-to-run noise of the 2,000-game page benchmark, 18-24 ms, which was measured before the join).
  - *Log out* (`POST /logout`) removes the cookie in this browser **and deletes its sign-in row**, so a copy of the cookie elsewhere stops working at once. The user's other devices have rows of their own and stay signed in.
  - *Sign out one device* (`POST /settings/devices/{id}/sign-out`, from "Active sessions" on the settings page) deletes that row; the device is signed out on its very next request. Only the signed-in person's own rows can be reached. Signing out this browser's own row behaves like "Log out".
  - *Log out other devices* (`POST /logout/others`, `crud.revoke_other_sessions`; the button is in the settings only, not on the main page) deletes every one of the user's rows except the caller's own, in one statement, and sends the person back to the settings. That ends every other login, a stolen or forgotten cookie included, because a cookie without its row is not a login. It used to be "Log out on all devices" (`/logout/all`) and signed this browser out too; "Log out" does that.
    (Until migration `a9c3e7b25d41` a per-user counter, `users.session_version`, was raised as well and carried in the cookie as `sv`. It had become redundant with the rows, so it was dropped; an old cookie that still carries `sv` is simply accepted or refused by its row.)
  - A cookie is accepted only if `sid` names this user's row **and the user exists**. Cookies without a `sid` (before the devices list existed), forged or mistyped values, someone else's `sid`, and cookies of deleted users all count as logged out and are cleared in the response. The last case
    matters for the delete-my-data work: a still-signed cookie can no longer re-create a deleted account.
  - Rows: `crud.create_session` runs at sign-in (the callback). It deletes this user's rows unused for longer than the cookie lives (`session_max_age_seconds`), then keeps at most 20 (`MAX_SESSIONS_PER_USER`), dropping the least recently used, in one transaction with the insert. Rows of people who never sign in again stay until their account goes (at most 20 each).
    `last_used` is refreshed at most once a day, like `last_seen` (`crud.touch_session`, one conditional UPDATE). The label ("Firefox on Linux") is guessed from the User-Agent by `app/account/device_label.py`; only the label is stored, never the header, never an IP address.
    The migration `d7a2f5c9e813` starts the table empty, so **every cookie issued before it stops working once**: everyone signs in again (harmless before launch; a deliberate step to know about if it is ever applied to a live site).
    The later migration `a9c3e7b25d41` (drops `users.session_version`) signs nobody out: the rows stay. Its downgrade puts the column back at 0 but an older version of the code also wants `sv` in the cookie, so after going back everyone signs in once more.
    `list_sessions` orders by `last_used`, then `created_at`, newest first (`last_used` is a date, so two devices used the same day are told apart by their sign-in time); the settings page puts this browser's own row on top.
  - Both logouts are POST (a GET that changes state can be fired by any page that embeds a link or image).
  - Nothing ends sessions automatically yet, apart from the cookie's own expiry and "Log out other devices". A future "my account was compromised" flow would call `revoke_all_sessions`.
- **Steam being down means nobody can log in** (people already logged in keep working).
- **Cookie settings (configured in `app/main.py`):** `HttpOnly` and `SameSite=Lax` (both set by Starlette), `Max-Age` from
  `SESSION_MAX_AGE_SECONDS` (default 30 days), and the `Secure` flag whenever `APP_BASE_URL` starts with `https://`
  (`Settings.session_https_only`), so there is no second setting to forget in production. `Secure` is only a header attribute, so it works behind
  a TLS-terminating proxy. Starlette re-issues the cookie on **every** response while the session has data (checked in its source and
  against a running server), so the 30 days is an **inactivity** limit: someone who visits at least monthly stays signed in.
  Side effect: every response from the app, including `/static/...`, carries `Set-Cookie`. Serve `/static` from Nginx directly
  (already the plan, item 6 below), not through the app, or caches will refuse to store those responses.
- **Cross-site requests: SameSite=Lax plus an Origin check.** A browser attaches `Origin` to a cross-origin POST,
  so `OriginCheckMiddleware` (`app/security.py`) answers 403 to any POST/PUT/PATCH/DELETE
  whose `Origin` is not the origin of `APP_BASE_URL`, including the literal `null` (a browser gets the themed "Request refused" page, a script gets plain text).
  A request with **no** `Origin` passes: that is a non-browser
  client or a very old browser, and for those SameSite=Lax stays the protection. The check stops other *websites* from driving a visitor's browser;
  it does not stop scripts and curl, which can send any header, and it is not a login check. Two consequences: behind Nginx `APP_BASE_URL` must be
  the public `https://` address (it already has to be, for the `Secure` flag and the login callback), and in development the site must be opened at
  exactly `APP_BASE_URL`, because `http://127.0.0.1:8000` against `http://localhost:8000` is another origin and every POST then gets this 403.
  Not built: a per-form CSRF token. With Origin plus SameSite=Lax it would only add protection for a browser that sends neither.
- **Authorization rule for every future endpoint:** take the SteamID from the session, never from the request body or
  URL. The existing endpoints already do this (e.g. `set_included` filters by the session's SteamID, so forged appids
  can't touch another user's data).
- **Security fix made while writing this document:** the old callback verification proved the assertion was genuine
  but not that it was meant for *our* site, so a malicious site could replay a genuine Steam login from one of its
  visitors to our callback and log in as that visitor. `verify_login_callback` now requires `mode=id_res`, a
  `return_to` that matches our callback, and `return_to` to be among the fields Steam signed. Tested.
- **The login URL is a one-time proof, and it is written to logs.** The callback's query string holds Steam's signed
  assertion (`openid.sig`, `openid.response_nonce`, ...), and uvicorn's access log prints the full URL of every request.
  Anyone who can read the logs could replay that URL against our callback. Three layers now limit this:
  1. *Not logged:* `app/log/filters.py` replaces the callback's query string with `[redacted]` in uvicorn's access log
     (checked against a real uvicorn 0.30.6 process: the line shows `/auth/steam/callback?[redacted]`; without the filter the
     signature is printed). Other requests keep their query strings.
  2. *Short-lived:* `verify_login_callback` requires `response_nonce` to be signed and its timestamp to be at most 10 minutes old
     (and at most 2 minutes in the future, for clock skew), checked before calling Steam. If login suddenly fails for everyone, a
     badly wrong server clock is the first thing to check.
  3. *Single-use (assumed, not verified):* the OpenID spec says the provider must not confirm the same assertion twice. I could
     not test Steam's behavior from the sandbox, so a leaked URL is replayable for up to 10 minutes if Steam does not enforce it.
     The strict fix is a table of seen nonces (insert, and refuse on conflict; delete rows older than the window). Not built:
     it adds a table and a cleanup job for a risk that layers 1 and 2 already shrink a lot.
  The callback also answers with 303 See Other instead of Starlette's default 307: after a GET that sets a session, 303 is the
  conventional "go look at this page" status.
  **Other places that log URLs:** Nginx (use `$uri` instead of `$request_uri` in the `log_format`, or `access_log off` for this
  location), and any server that replaces uvicorn's access logger (gunicorn has its own). Part of the Nginx work, section 10, item 6.

**What a visitor sees.** `GET /` without a valid session renders `templates/landing.html`, not the app: what the site does, what it keeps, and at the end the one sign-in form
(every "Log in" link is an anchor to it, so there is one terms checkbox and no script is needed). It reads nothing from the database.
Its screenshots are optional files in `app/static/landing/` (`routers/pages.py: landing_screenshots`). The claims on it must stay true to the privacy policy.

## 3. What a request costs

| Action | What happens | Cost |
|---|---|---|
| Open the page | Read cookie -> check its sign-in row (one join with the user) -> read the user's games from the DB -> render HTML | 18 ms for a 2,000-game library, 577 KB raw but **14 KB gzipped** (measured) |
| Tick games + Apply | One `POST /games/inclusion`: a single UPDATE for the whole batch | 7 ms for 500 changes (measured) |
| Pick a game | Read the user's included games, choose one in Python | cheap |
| Fetch my games | Call Steam's `GetOwnedGames`, then insert/update every game | **the expensive one**; after the bulk upsert (section 5, item 1) ~0.27 s first sync and ~0.29 s re-sync of 2,000 games on a local SQLite file, down from ~2.1 s and ~1.0 s (measured, sandbox, one core). On a local PostgreSQL 16 over loopback, no PgBouncer: ~0.24 s first sync, ~0.22 s re-sync (median of 5, measured); a real network adds a round trip per statement, and a sync is two statements per 150 games |
| 404 page | Render a template | ~1 ms (measured) |
| `POST /settings/wallpaper` | Download ~150 covers, render, encode (synchronous, one at a time per process; one a day per person, 6 an hour per address as a backstop) | ~1-3 s CPU and ~255 MB RAM at 4K (measured, excluding download time) |

## 4. What is stored where

| Where | What | Notes |
|---|---|---|
| Browser cookie | Signed `{steamid}` | the only credential |
| Browser localStorage | `theme`, `unlockedThemes` | per browser, never sent to the server |
| DB, **global** (shared by everyone) | `games`: appid + name (+ future metadata, genres, content flags) | one row per game ever seen, however many users own it |
| DB, **per user** | `users` (steamid, persona_name, created_at, encrypted account ID), `user_games` (steamid, appid, included_in_random, completed, hidden, added_at), `folders` and `folder_games` (a person's own groups of games) | scoped by SteamID |
| Disk | one wallpaper JPEG per user | regenerable, so it needs no backup |
| Nowhere | passwords, e-mail, Steam tokens, cover art copies | |

Sizes **(estimate)**: a `user_games` row is on the order of 100 bytes with its index. 100,000 users x 300 games =
30 million rows = a few GB, well within PostgreSQL. SQLite could also *hold* that; what it can't do is accept many
simultaneous writers (next section). Searching or joining by primary key over hundreds of thousands of rows is fast
in both.

## 5. A thousand people at once

"1,000 concurrent users" is not 1,000 simultaneous requests. If each person does something every ~30 s, that is
roughly 30 requests per second **(estimate)**. At 18 ms for the heaviest page that is about half a core
**(measured/estimate)**, so ordinary browsing is not the problem. These are:

1. **Library sync (the hot spot).** Row-by-row ORM work: ~2 s of CPU for a 2,000-game user, worse with a networked
   database. If 100 people press "Fetch my games" in the same minute, that is minutes of queued work and a stalled
   server. *Fix:* bulk upsert (`INSERT ... ON CONFLICT`), a per-user cooldown (`users.last_synced_at`, e.g. 10 minutes),
   and a global cap on concurrent syncs.
   **Implemented** (`db/crud.py: upsert_owned_games, claim_sync`, `routers/library.py: _sync_slots`):
   - *Bulk upsert:* two multi-row `INSERT ... ON CONFLICT` statements per 150 games, in one transaction. Existing rows and the
     user's flags are never rewritten (`DO NOTHING` / a `WHERE name differs` guard).
   - *Cooldown:* `claim_sync` is a single conditional `UPDATE ... WHERE last_synced_at IS NULL OR <= now - cooldown`, so the
     database decides the winner of simultaneous requests (verified with 8 threads: exactly one granted). The timestamp is
     written *before* Steam is called. If Steam then fails, `release_sync_claim` puts the old value back (compare-and-set on
     our own timestamp), so an outage never locks users out of retrying. `SYNC_COOLDOWN_SECONDS` (default 600).
   - *Concurrency cap:* an `asyncio.Semaphore` of `MAX_CONCURRENT_SYNCS` (default 4) **per worker process**. When full, the user
     is told to retry instead of queueing. The cap is checked before the cooldown is claimed, so a "busy" answer costs nothing.
   - *Steam failures:* every Steam call has a 10 s timeout. Timeouts, network errors, 429 and 5xx raise `SteamUnavailableError`;
     a 401/403 (bad API key) deliberately does not: it raises `SteamRequestError`, so a config bug cannot masquerade as an outage.
     Both errors are raised `from None` and built from the status code only, because httpx's message contains the request URL and
     therefore the API key; `main.py` also pins the `httpx` logger to WARNING for the same reason (it logs URLs at INFO). No automatic retry or backoff
     in the request path: a user is waiting, so we say "try again" instead. Backoff belongs to the metadata job (slice C).
   - *A rejected key* (`SteamRequestError`, handled by `steam_rejected` in `main.py`) is answered with a themed 500 page ("Something is wrong on our side")
     or JSON for non-browsers, and an **ERROR line in the log**, which is how the owner finds out: watch for it in production.
     The page never mentions the key or any setting and offers no retry, because trying again cannot help until the key is fixed. The sync cooldown is
     given back, so people can fetch at once after the fix. It is a 500 on purpose, unlike the 503 of an outage: monitoring should treat it as our fault.
   - *Any other unplanned error* becomes a themed 500 page ("Something went wrong on our side") or `{"detail": "Internal server error"}` for non-browsers (`server_error` in `main.py`).
     Starlette builds that response **outside** the middleware stack, so the handler adds the security headers itself, the page cannot use the session or the
     database (the failure may be exactly those), and the error text never reaches the response. The traceback is logged once, by uvicorn (`uvicorn.error`).
     A "Report this problem" button belongs on this page and on the rejected-key page once there is somewhere to send reports (an address, or a form); the templates mark the spot.
   - *At login,* an unreachable Steam renders a themed 503 page ("Steam isn't answering") with a retry button, instead of the
     generic login failure. Nginx must not replace this response with its own error page (`proxy_intercept_errors off`).
2. **SQLite allows one writer at a time.** Concurrent syncs/Applies queue up and eventually fail with "database is
   locked". *Fix:* PostgreSQL, in development as well as production (already in the stack; `DATABASE_URL` selects it; Alembic migrations apply).
   Development moved to PostgreSQL so that what runs on the laptop is what runs in production; SQLite remains only for the fast default test run.
3. **Thread pool vs connection pool mismatch.** The app runs its synchronous DB calls in a thread pool (AnyIO's default is
   40 threads) while SQLAlchemy's default pool is 5 + 10 overflow connections. Under load, threads wait for
   connections (30 s default timeout). Each uvicorn worker has its own pools, so total connections = workers x pool.
   *Fix:* size the pool deliberately, put PgBouncer in front (check how it interacts with your driver's prepared
   statements in transaction-pooling mode), and watch `max_connections`.
   **Implemented** (`db/session.py: connect_args_for, pool_options_for`; settings in `config.py`):
   - *Pool:* per worker process `DB_POOL_SIZE` 10 + `DB_MAX_OVERFLOW` 10, `DB_POOL_TIMEOUT_SECONDS` 10 (a request fails after 10 s instead of
     SQLAlchemy's 30 s; a request stuck that long only makes the pile-up worse), and `pool_pre_ping` on, so the first request after a
     PgBouncer or PostgreSQL restart does not fail on a dead connection. The rule: workers x (size + overflow) must stay below PgBouncer's
     `max_client_conn` (200 in the dev compose file). What decides how many *PostgreSQL* connections exist is PgBouncer's `default_pool_size`,
     not these numbers; without PgBouncer, every pooled connection is a PostgreSQL backend and the total must fit `max_connections`.
     SQLite gets none of these options.
   - *Prepared statements:* psycopg 3 prepares a query on the server after its 5th use, on one server connection. Behind transaction pooling
     the next transaction can run on another connection, where that statement does not exist. `prepare_threshold=None` turns the automatic
     preparing off; the app and Alembic both use it (`connect_args_for`). Checked against a live server: by default the connection held 1
     prepared statement after 8 identical queries, with the setting 0. psycopg's documentation describes another route from 3.2 on
     (PgBouncer 1.22+ with `max_prepared_statements` above 0, and libpq 17+); it needs three versions to line up, so it is not used.
   - **Verified against a real PgBouncer** (1.22.0 from Ubuntu, in transaction mode with SCRAM and the settings of `docker/pgbouncer/pgbouncer.ini`; the
     compose file pins the community image `edoburu/pgbouncer:v1.26.0-p0`, which I could not run in the sandbox because it has no Docker daemon):
     - *Prepared statements:* with `default_pool_size = 1` to force sharing, two psycopg connections alternating transactions got
       `DuplicatePreparedStatement: prepared statement "_pg3_0" already exists` without the setting, and no failure with `prepare_threshold=None`.
       The same happened with PgBouncer's built-in `max_prepared_statements` (I did not look up its default for 1.22), so do not count on it.
     - *Load:* 60 threads x 20 iterations of the app's own functions (session check, library read, cooldown claim, tick/untick) through port 6432:
       no errors, and PostgreSQL saw 10 backends (PgBouncer's `default_pool_size`) while the app's pool held 10 client connections.
     - *Migrations* also run through PgBouncer (`upgrade head`, `check`), but still go direct by default (see section 10, item 2).
     - *Healthcheck noise:* `pg_isready` without a user connects as the container's default user, which PgBouncer rejects and logs
       (`no such user: <name>`) on every check. The compose healthcheck now names the user and database, and successful connects/disconnects are not logged.
4. **Steam's limits.** I believe the Web API key is limited to roughly 100,000 calls per day, and that the Store API
   (`appdetails`) is rate-limited much harder (commonly reported around 200 requests per 5 minutes per IP) and
   undocumented. **Verify both.** Consequences: never call the Store API per user request; fetch metadata in a
   background job, once per game for everyone; handle HTTP 429 with backoff; show the user a friendly cooldown message.
5. **Heavy jobs** (wallpaper): one at a time per process, queued, rate-limited per user, ideally in a separate worker
   so a memory spike (255 MB at 4K) can't take the web workers down.
6. **Page weight.** 577 KB of HTML for a 2,000-game library is mostly repeated markup; enable gzip in Nginx (-> 14 KB).
   Very large libraries (5-10k games) may eventually want pagination or a virtualized list; revisit if it feels slow.
7. **Per-process state.** SlowAPI's default in-memory counters and our render semaphore are **per worker**. With N workers
   a limit of 10/minute is really up to 10 x N. Use Nginx `limit_req` (shared, coarse, per IP) for the front line and
   SlowAPI with a Redis backend if per-user limits must be exact.

Things that do **not** need changing: authentication (stateless), the Apply endpoint, the pick, the 404 page, the
static files (serve them from Nginx).

Will it work exactly the same for any user and any number of users? Yes, by design: every request is "cookie ->
SteamID -> queries filtered by that ID", with no per-user server memory and no admin concept. The caveats are the
list above, which are about *throughput*, not correctness.

### Load test (step 6)

`scripts/load_test.py` (usage in the README) drives the real app over HTTP with forged signed login cookies: 50% library page, 30% "Pick a random game", 20% Apply, with a random pause. The mix is an assumption, not a measurement of real behaviour.
Sync, Steam login and everything behind Nginx are left out on purpose. Its tests cover the cookie format, the safety rules (this machine only, only its own fake data) and a full run against the real app, so a change to login or the origin check breaks a test and not the day of the test.

**One run in the development sandbox (measured once; PostgreSQL 16 behind PgBouncer 1.22, 2 uvicorn workers, 2 CPU cores shared with the load generator, 800-game libraries, 40 virtual people, mean pause 0.3 s):**

| Run | Requests/s | p50 | p95 | Errors |
|---|---|---|---|---|
| default pool (10 + overflow), first run | ~47 | 32-61 ms | **2.0-3.2 s** | 0 |
| default pool, later run, same settings | ~100 | 34-55 ms | 0.15-0.24 s | 0 |
| pool of 1 per worker, no overflow, 1 s wait, 80 people and no pause (forced exhaustion) | ~90 | 0.4-1.0 s | 1.6-1.9 s | 503 on 38%; plus 23 "not signed in" answers because 80 people were run on 60 seeded users (my mistake, which is why the report now explains a 401) |

What these numbers do and do not say:

- **The slow first run is explained, and the cause is the test setup, not the app** (measured, second experiment below): a table that was just filled has no planner statistics until autovacuum analyses it, and a run that starts right after the seed measures the planner's guesses. `seed` now runs `ANALYZE` itself. My first run came right after a seed; the later ones did not.
**Second experiment (same sandbox; 100 users x 1500 games, 40 virtual people, mean pause 0.3 s, 2 workers; autovacuum switched off on the three tables so the effect is isolated):**

| Run | Requests/s | p50 (library page) | p95 (library page) |
|---|---|---|---|
| straight after the seed, no statistics | 10 | 0.3 s | **14 s** |
| after `ANALYZE` | 48 | 0.4 s | 1.6 s |
| after `VACUUM (ANALYZE)` | 49-52 | 0.4-0.5 s | 0.8 s |
| one person alone, same data | 2.8 (paced by the pause) | 34 ms | 58 ms |

- The library page is the expensive request: it carries **every game** of the library and is rendered on the server, about 25-35 ms of CPU for 1500 games here (800 games: ~21 ms; measured in-process, one core). One uvicorn worker is one event loop, so it cannot do better than ~30-40 such pages a second, and the render blocks that worker's other requests while it runs.
  At ~50 requests/s the two workers are the limit on this machine (CPU-bound; the 0.4 s median is queueing, not slowness of one request). That is a property of the page, not of the database: if capacity matters, the lever is a lighter page (paging or loading the list in pieces), not pool sizes. Not changed; rendering in a thread would not help, because it is CPU work.
- **The Windows and Ubuntu stalls are explained and fixed** (next section). Both machines of the author showed the same pattern at 15-50 people: medians of 10+ s, 503s, and even a database-free static file waiting 6 s,
  with a healthy database path (`scripts/db_latency.py`: connection 13-28 ms, query ~1 ms) and no event-loop block (asyncio debug mode). So it was not Windows, not Docker Desktop and not a slow database.
- The exhaustion run is a *behaviour* result and it is solid: with the pool far too small the app answered with the themed 503 page and `Retry-After`, wrote **one log line per failed request** (the exception class and the pool message, no traceback) and kept serving the requests that did get a connection (62% were 200). Recovery after the load stops was not timed in this run.
- A pool of 2 per worker was *not* enough to cause 503s at ~100 requests/s: each request holds a connection for only a few milliseconds, so ~3 are in use at once. The default of 10 + overflow is therefore generous for this mix; pool sizes matter when requests wait on something slow.
- These are not capacity numbers. A laptop or a sandbox sharing cores with its own load generator measures itself. The test is for comparing settings and finding breakage; the capacity of the real host is measured on that host.

### Database sessions and connections

**The finding (measured on the sandbox, mechanism inferred from the measurements, confirmed by the fix).** A request used to keep one SQLAlchemy session for its whole life, and a session keeps its database connection from the first query until it is closed.
Behind PgBouncer's transaction pooling that is one of only `default_pool_size` (10) real PostgreSQL connections, seen as `idle in transaction` while the request waited for a worker thread, for the event loop or for the page to render.
The first visit of a new person also *commits in the middle of the request* (`ensure_account_id` issues the account ID), so the request needed a second connection while holding the first.
With more simultaneous requests than connections, every connection was held by a request waiting for a worker thread, while all 40 worker threads were blocked waiting for a connection. Nothing could move until the 10 s pool timeout, which produced 503s and stalled the whole server, static files included.

| Same fresh data, 50 people, 2 workers, PgBouncer pool 10 | Requests/s | Library page p95 | Errors |
|---|---|---|---|
| account IDs already issued (the knot cannot form) | ~40 | 150 ms | 0 |
| first visits, before the fix | 5 | ~16 s | 503s |
| first visits, after the fix (`run_db`) | 42 | 207 ms | 0 |

Things that were tried and made no difference, so nobody repeats them: a bigger PgBouncer pool on warm data, `VACUUM`, `CHECKPOINT`, a faster disk. Fifty concurrent `ensure_account_id` calls alone took 0.25 s: the code is cheap, only the waiting was the problem.

**The rule now:** a request never holds a database connection while it waits. Request code calls `crud` only through `app.db.session.run_db`, which runs the function in a worker thread and closes the session in a `finally`, so the connection goes back before control returns to the event loop.
That is safe because every writer in `crud` commits for itself (`tests/db/test_crud_commits.py` fails on a writer that does not) and because `close()`, unlike commit, leaves loaded objects readable for the template.
`tests/db/test_db_connections.py` reproduces the knot in miniature (a pool of 2, 60 simultaneous first visits) and fails with the pool timeout when `run_db` stops closing.

**What this means for production:** the same knot could have formed there on a burst of first visits (for example a link shared in a popular place), so this is a real fix and not only a test-tool curiosity. Not changed, and still true: the library page is rendered on the event loop (~30 ms CPU for 1500 games), which caps one worker at roughly 30-40 pages a second.
Not yet confirmed on the author's own machines: the sandbox numbers above are mine; the Windows and Ubuntu runs need repeating with this change.

## 6. Which database

PostgreSQL, behind PgBouncer, is the database of development and production alike (`docker-compose.yml` runs it locally); concurrent writers,
`INSERT ... ON CONFLICT`, JSONB, real backups and replication. `DATABASE_URL` selects it (`postgresql+psycopg://...`) and has **no default**:
a missing value fails at start-up instead of quietly creating a SQLite file. `MIGRATION_DATABASE_URL` (optional) lets `alembic` use the direct
PostgreSQL port while the app goes through PgBouncer. README.md, "The local database", has the commands, including the one-off copy of an old
SQLite file (`scripts/copy_sqlite_to_postgres.py`: one transaction, refuses a non-empty target, compares row counts).

Use `127.0.0.1`, not `localhost`, in the database URLs on Windows: `localhost` resolves to `::1` first, Docker's published ports answer only on IPv4,
and each connection attempt paid a refused connect (~2.0 s, **measured** on the owner's machine). With `localhost`, `alembic current` took 63.6 s and a
new SQLAlchemy engine ~130 s before its first query; with `127.0.0.1`, `alembic current` took 2.9 s (1.5 s of that is Python and Poetry starting). Why the
first connection of an engine multiplied the 2 s into ~130 s is not understood; the fix was verified, the mechanism was not.

SQLite still works if you set it yourself, and the default test run uses it in memory because it is fast. It is more forgiving about types,
time zones and locking, so the move did turn up two problems that SQLite had hidden, both fixed:
timestamp defaults were timezone-aware and PostgreSQL shifted them by the server's UTC offset (`created_at` came back 3 hours ahead on a
server set to Europe/Kyiv), and Alembic crashed on a database URL with a URL-encoded password (`%40`), because Alembic's config reader treats `%` specially.
`scripts/check.ps1` (and `scripts/check.sh` on Linux) therefore also runs the whole suite on PostgreSQL (`pytest -p tests.pg_shim`, in its own `<name>_test` database) and applies the
migrations to a scratch `<name>_check` database.

What was run, on **PostgreSQL 16** (the server available where this was written; the dev compose file pins 17, which the owner runs):
all tests pass with the server's time zone set to Europe/Kyiv; `alembic upgrade head`, `downgrade base`, `upgrade head` again and `alembic check`
are clean; exactly one of 8 simultaneous `claim_sync` calls is granted (the same result as on SQLite); and a 2,000-game SQLite database (with a
bumped `session_version`, a cooldown timestamp, Cyrillic names and unticked games) was copied with `copy_sqlite_to_postgres.py` and read back
through the app's own functions. PgBouncer was also run for real (section 5, item 3). Not run by me: the compose file itself and the PostgreSQL 17 image; the owner has started the stack.

## 7. Where cover images live

**Recommendation: don't store cover art at all; hotlink it.** The game card's `<img>` points at Valve's CDN, so the
browser fetches it directly.

| Option | Pros | Cons |
|---|---|---|
| **Hotlink the CDN (recommended)** | zero storage and bandwidth for us; always current; the clearest case of *displaying* art | depends on Valve's CDN being up; visitors' IPs reach Valve (mention in the privacy policy); asset URLs have changed before |
| Files on disk served by Nginx | fast, ours to control | storing copies re-opens the legal question; ~50-100 KB per cover, so 100k games is on the order of 5-10 GB |
| Image bytes in the DB | one place | bloats the DB, backups and replication; poor fit for PgBouncer; no upside over files |

Details: store in the DB only which image to use per game (the URL returned by `appdetails`, e.g. `header_image`, plus a
`has_portrait` flag found once by the background job), not the image. Most games have a portrait ("library")
cover; some don't - fall back to the wide header image for the card. The wallpaper only ever uses portraits and, as
built, keeps nothing on disk except the finished wallpaper. If load ever demands caching, an Nginx `proxy_cache` in
front of the CDN does it without touching the database - but that is still storing copies, so decide the legal
question first.

Wallpapers (built): one file per user (`MEDIA_DIR/wallpapers/<steamid>.jpg`, the name built only from the numeric SteamID),
replaced atomically (`.jpg.part` then `os.replace`) on regeneration and served to its owner only. The file is the truth for
"does this person have one"; the only database state is `users.use_wallpaper`, whether it is the page background.
The size is fixed at 4K (`WALLPAPER_SIZE`; a size choice may come later), the covers are one height with a 3 px `GAP`, and the one-a-day rule
is read off the file's own time (`storage.cooldown_remaining`), so it needs no column. There is no preview on the settings page: the download is the picture.
`GET /wallpaper.css` is a per-user stylesheet (`body { background-image: url(/wallpaper.jpg?v=<mtime>) }` while the switch is on, empty
otherwise; `private, no-cache, Vary: Cookie`), because the CSP forbids inline styles. `/wallpaper.jpg?v=` is `immutable` for a year: the
version in the URL changes with every new file. The build runs inside the request (limit 45 s, under Nginx's 60 s `proxy_read_timeout`);
a per-process guard refuses a second build for the same person. This replaces the background job + polling that was planned: simpler, and
enough while a person may make one a day and one render runs at a time. If it ever times out in practice, move `build_wallpaper` into a worker.
It is derived data: if the volume is lost, users regenerate it.

## 8. Proposed data model

**Global (one row per game, shared by all users)**

- `games` (exists: appid, name) + metadata: `short_description`, `release_date`, `metacritic_score`, `metacritic_url`,
  `platforms` (windows/mac/linux), `header_url`, `has_portrait`, `metadata_status` (ok / not_found / failed),
  `metadata_fetched_at` (so failures aren't retried every time).
- `genres(id, name)` + `game_genres(appid, genre_id)`; the same pattern for Steam "categories" (multiplayer,
  controller support, ...). Only what you *filter* by gets normalized tables.
- Rarely-filtered extras (trailers, screenshots, website/social links) can live in one JSON column.
- If translations are coming (Ukrainian planned), put translatable text in `game_texts(appid, lang, short_description,
  ...)` from the start instead of columns on `games`; Steam's API can return text in other languages.
- **Sources to confirm:** Steam's `appdetails` provides genres, categories, short description, Metacritic score/URL
  and Steam-hosted trailers (I believe), but **not** YouTube links, social links, or Steam's user "tags" - those need other
  sources (e.g. IGDB for websites/socials, a separate service for tags). YouTube's search API is quota-limited, so look
  trailers up rarely and cache the result.
- **Security:** `appdetails` descriptions can be HTML (`detailed_description`, `about_the_game`). Never render them
  unsanitized; either store only the plain-text short description or sanitize with an allow-list library before saving.

**Per user (always filtered by SteamID)**

- `users` (exists) + `last_synced_at`, `persona_name` and `account_id_encrypted` (the account ID, section 9). (`session_version` was added and later dropped, see section 2.)
- `user_sessions` (exists): one row per signed-in browser (`id`, `steamid`, `created_at`, `last_used`, `device`); see section 2. Listed in the privacy policy and the data export (without the id); `crud.delete_user` removes the rows (no `ON DELETE CASCADE`).
- `user_games` (exists): `included_in_random`, `completed`, `hidden`.
  The random pool is *ticked and not completed and not hidden*: "completed" wins over the tick (and leaves it as it was, so un-completing restores the
  game exactly), while a completed game stays in the list and on the wallpaper. Set with the "Completed" toggle on a library row (`POST /games/completed`).
- **Hidden games (built).** `user_games.hidden`, a boolean with two states: visible (the default) and hidden. A game becomes hidden in one of two ways:
  the user hides it on purpose (the "Hide" button on a library row, `POST /games/hidden`), or a re-sync no longer finds it in the Steam library
  (`crud.sync_library`). The row is never deleted and keeps `included_in_random`, `completed` and its folder memberships, so a game that comes back
  has lost nothing. The library list, the random pool, the counters and the wallpaper skip hidden rows; the data export lists them with `hidden: true`.
  The person brings games back in the settings ("Hidden games", `POST /settings/hidden/unhide`, one or all).
  An earlier draft had three states (`visible` / `missing` / `hidden`). It was dropped because telling "hidden by the user" from "gone from Steam"
  apart needs a second column, and nothing in the UI needs that difference. The price of two states: the table cannot say *who* hid a game, so the
  sync only ever moves a game visible -> hidden, never back. A game that returns to the Steam library stays hidden until the user unhides it.
  If that ever proves annoying (for example after a refund or a family-sharing change), the fix is a second column that records the origin, not a third state.
  **Guards.** The sync hides nothing unless both pass, and says so in a dialog when it skipped hiding:
  1. *Zero-games guard.* A private profile makes `GetOwnedGames` return zero games (README, "Known limitations"). An empty answer is read as
     "no information", never as "everything was removed" (notice `sync_empty`).
  2. *Threshold guard.* If the sync would hide more than `max(sync_hide_free_allowance, sync_hide_max_share x visible games)` it hides nothing
     (notice `sync_threshold`), so a partial or glitched answer from Steam cannot empty a library. The defaults (10 games, 50 %) are a first guess,
     not measured: tune them once real sync results exist. They are settings (`app/config.py`), not literals.
  Decided: the user cannot override the threshold guard. They can hide the games themselves with the button, which is the same result without a mode
  that exists only to bypass a safety check. Revisit if people ask for it.
- **Custom folders (built).** A person's own named groups of games, for finding and grouping: `folders(id, steamid FK, name, created_at)`, unique on
  (steamid, name), and `folder_games(folder_id FK ON DELETE CASCADE, appid, steamid, added_at)` whose key is (folder_id, appid) and which points at the
  person's own `user_games` row (steamid + appid). That composite foreign key means a folder can only ever hold a game its owner has, and PostgreSQL says so
  by itself (the code ignores an appid the person does not own, like `set_included` does; a test on real PostgreSQL showed the database refusing the rest).
  Models `Folder` and `FolderGame`, code in `crud` (`create_folder`, `rename_folder`, `delete_folder`, `get_folders`, `get_folder_games`, `set_folder_members`),
  endpoints in `routers/folders.py`, migration `f6b2d8e4a713`.
  - **Hidden games keep their folders.** Membership lives in `folder_games`, never on `user_games`, so hiding (by hand or by a sync) touches nothing there.
    The folder views and counts skip hidden games, and unhiding shows the game in the same folders again. A game can also be put in a folder while hidden.
    The data export lists every membership, hidden games included, because they are stored.
  - **Rules.** A name is trimmed and its inner whitespace collapsed, at most 40 characters, printable only (a NUL is refused: PostgreSQL does not store it),
    and unique per person ignoring capital letters (the database constraint only stops an exact repeat, so `crud` compares with `casefold()` first and keeps
    the constraint for two presses at once). At most `max_folders_per_user` (20) folders per person, a setting, quoted in the privacy policy (a test ties the two).
    Folders never touch `included_in_random`, `completed` or `hidden`, and they are not a second pool: a pick limited to folders keeps only the games that are in the usual pool
    (ticked, not completed, not hidden) AND in one of the folders. They narrow the pick, they cannot widen it.
  - **Someone else's folder is a 404**, the same answer as for an id that does not exist, so a response never confirms that another person has a folder.
  - **Returned values are plain.** `run_db` closes the session and a commit expires an ORM object, so the CRUD functions return `FolderInfo` tuples, not `Folder` rows.
  - **`folders.id` is a generated number**, so `scripts/copy_sqlite_to_postgres.py` moves PostgreSQL's id counter past the copied ids (`reset_sequences`); without it the first
    folder made after a copy collides with a copied id. (Shown on a real server: the failure is a primary-key violation.)
  - **The UI (built).** `index.html` (aside `#folders-panel`, the row button, four dialogs), `static/js/folders.js`, `static/css/folders.css`, and one more read endpoint,
    `GET /games/{appid}/folders` (`crud.get_game_folder_ids`), which the row's picker uses to tick the folders a game is already in.
    - **Two panels, one open.** The left column (`.side-column`) holds "Your library" and, under it, "Folders". Pressing the head of the closed one opens it and shrinks the other to its
      heading (chevron down = closed, up = open, the same sign the folders use). The page opens on the library. The + on the Folders head is not part of that press.
    - **A folder row** is a head and the games in it. Pressing anywhere on the head (but its small buttons) opens or closes it. An empty folder shows "empty" and cannot be opened.
      The + adds games to that folder (only the games not in it yet are listed) and is off when the folder already has every game the library shows. The pencil, small at the
      bottom right of the name, renames in place: Enter or the check saves, Escape or a press elsewhere cancels. The trash asks first. Deleting was not in the first sketch but the
      cap of 20 would be a dead end without it. The games stay in the library.
    - **"active" and the pick.** An open folder shows a small accent-coloured "active" after its name, because while the Folders panel is on screen "Pick a game for me" picks only from the
      open folders (all of them together, a game in two counts once). With the library panel on screen, or with no folder open, it picks from the whole library as before. The ticks and
      Completed still apply, so a folder can leave the pool empty (`folder_none_included`, the dialog says so and what to do). `wishlist.js` reads the open rows and sends their ids,
      `crud.get_user_games(folder_ids=...)` filters and checks that every id is the person's. The word is markup plus CSS (`.folder.is-open .folder-active`), no script sets it.
      This is a decision of the owner's, not a default: the first version of the folders did not touch the pick at all.
      The same scope is shown twice more: with the Folders panel on screen and no folder open, the library's collapsed head shows its own "active" (`.library-active`, shown under `.library-panel.is-scope`,
      which `folders.js` sets), and the main panel's "N of M game(s) are in the random pool" counts the open folders instead of the library (`updateCounts()` in `folders.js`, worked out from the page:
      saved tick and not completed, no extra request, because the library cannot change while the Folders panel is on screen).
    - **The row button** (folder-plus, before Completed and Hide) opens a picker with one tick per folder. A tick is saved at once, like Completed and Hide, and put back if the request fails.
    - **One choosing pop-up for two jobs:** a new folder (name field plus the whole library) and adding to a folder. It lists the games of the library panel's own rows and marks a completed game.
      **Hidden games are not listed**, because the library and the folder views do not show them either (a hidden game put into a folder would raise the folder's count by nothing the person could see).
    - **No browser state is trusted.** The server renders the panel, `folders.js` takes the folders from it and renders every row again from a `<template>` that is the same macro, so the two cannot drift.
      After a make or a rename the list is read from the server again, because the order is Python's `casefold()` and a JavaScript comparison would not match it for every name.
      The games of an open folder are asked for again whenever the panel is shown. Hiding a game in the library sends `library:hidden`, and the counts are fetched again (a folder's + depends on them).
    - **Names are checked twice.** `folders.js` checks first (empty, too long, a clash ignoring capitals) so the mistake is told at once, on the field itself with the browser's own validation bubble.
      The server has the last word, and its code (`name_taken` after a press in another tab) is shown the same way.
    - **Icons** are inline Lucide SVG from `templates/_icons.html` (credit and licence texts: `NOTICE`, `static/icons/LICENSE-lucide.txt`), drawn in the text colour so they follow the themes.
    - **Tests:** `tests/api/test_folders_page.py` (markup, escaping, and that the script's strings, ids and error codes match the template and the router), `tests/unit/test_icons.py`.
      The behaviour of `folders.js` itself is checked in a real browser, not by a test in the repository.
  - **Not built yet:** "Never played" stays a filter on playtime, which means storing `playtime_forever` on `user_games` (I believe `GetOwnedGames` returns it).
- **Wishlist (backend and panel built; the game card is not).** Games the person does NOT own, so they do not fit `folder_games` (which points at `user_games`). `wishlist_games(steamid FK, appid FK, priority,
  date_added, included_in_pick)`, keyed by (steamid, appid), model `WishlistGame`, migration `a3d7f1c85e92`; code in `crud` (`sync_wishlist`, `get_wishlist_games`, `set_wishlist_ticks`,
  `get_wishlist_pick_pool`, `remove_from_wishlist`), Steam calls in `app/steam/client.py` (`get_wishlist`, `get_store_items`), the fetch in `routers/library.py` (with the library, see Limits) and the other endpoints in `routers/wishlist.py`.
  - **What Steam really answers** (recorded with `scripts/probe_wishlist.py` on 2026-11-19): `IWishlistService/GetWishlist/v1` needs the Web API key; without one it answers HTTP 200 with an
    EMPTY `response` and the header `x-eresult: 15`, which looks exactly like an empty wishlist, so the client reads the header (1 = fine) and never trusts the body alone. Its items are
    `appid`, `priority`, `date_added` (Unix seconds). `IStoreBrowseService/GetItems/v1` answers the same with and without a key: `name`, and the price as the STRING
    `best_purchase_option.final_price_in_cents`. So only the wishlist itself needs the key. **Private profiles:** the owner reported on 2026-11-21 that both the library and the wishlist fetch worked for a private profile. Not recorded is whether
    that was the account that owns the API key, which Steam may treat differently from other people's accounts (I am not certain), so the privacy hints in the messages and the legal texts stay as they were until a second account has been tried.
    The code treats any eresult other than 1 as "could not read it" (`?wishlist=unreadable`) and an empty list with eresult 1 as an empty wishlist, so a private profile that answered the second way would empty the stored copy.
    Also not measured:
    what a wishlist longer than a few hundred games does to GetItems (`STORE_ITEMS_PER_REQUEST = 50` ids per request is a modest guess, not a measured limit).
  - **A mirror of Steam's list.** A fetch adds new games (ticked), refreshes `priority` and `date_added`, and drops games Steam no longer lists (bought, or removed on Steam); a person's tick
    survives every re-fetch. An empty answer empties the copy: there is no other way to clear it, and the loss is only the ticks. Alphabetical order is by name, as everywhere (Python's `casefold()`);
    `priority` and `date_added` are stored and not used yet.
  - **Names, covers, prices.** Names go into the shared `games` table (a game Steam does not name gets "App <id>", which never overwrites a real name). A **cover needs no column**: the
    portrait URL is built from the appid (`app/wallpaper/covers.py`). The price is `games.price_usd_cents` + `price_fetched_at`, read from the US store only, because the table is shared by everyone;
    it is a hint, as old as its date. Free, unreleased and not-for-sale games have no purchase option, so no price.
  - **One fetch, one cooldown.** "Fetch my games" (`POST /games/refresh`, `routers/library.py`) fetches the library FIRST and then the wishlist, under the one cooldown `users.last_synced_at`
    (`SYNC_COOLDOWN_SECONDS`, 600), the one slot pool and the one 5-a-minute address limit. There is no separate wishlist button, clock or setting any more. The library is stored before the wishlist is
    tried and is never undone by it. What the wishlist did is carried back on the redirect as `?wishlist=` next to `?notice=` (whitelisted in `routers/pages.py`): `unreadable` (Steam answered but would not show the list: the
    cooldown is KEPT, asking again straight away gets the same answer), `unavailable` (Steam stopped answering: the cooldown is GIVEN BACK so a retry is possible at once), `truncated` (it worked, the list was cut to the cap).
    A plain success says nothing. If the library part fails, the wishlist is not even asked for. Nothing of the wishlist is stored unless both of its Steam answers (the list, then the game details) arrived.
    `users.wishlist_fetched_at` is no longer a cooldown: `sync_wishlist` stamps it in the same transaction as the list, which is what "never fetched" is judged by.
  - **Other limits.** `POST /wishlist/bought` has the same 5 a minute (`WISHLIST_FETCH_LIMIT`), the library's cooldown and a slot pool of its own (503 `busy`). The cap is `max_wishlist_per_user` (1000, quoted in the
    privacy policy and shown under the panel's count as "N games max", a test ties them); a longer wishlist keeps the most recently added games and says `truncated`. Only the games that will be kept are asked about.
  - **"Bought"** takes a game off the stored wishlist only once the library holds it (a hidden game still counts as owned): if the library already has it there is no Steam call; otherwise the library
    is fetched through the SAME cooldown as "Fetch my games" and merged the same way (with the same hide guards). If the game is still missing, `bought: false`, and the page says to double-check on Steam.
    Steam's own wishlist cannot be changed from here.
  - **Hidden games and the wishlist.** Membership lives in `wishlist_games` and nothing in the hide code touches it; a game can be on the wishlist and in the library at once (it is
    dropped by the next fetch, or by "Bought"). There is no hide for wishlist games.
  - **Privacy and deletion.** A row in the policy table, the export (`wishlist` section and `wishlist_last_fetched_at`), `crud.delete_user`, the copy script and the drift tests all cover it.
  - **The panel** (`index.html` aside `#wishlist-panel`, `static/js/wishlist.js`, `routers/pages.py` `index_context`). Server-rendered from the stored copy, so the first paint needs no script; the script
    only adds the behaviour. Rules worth knowing before touching it:
    - **The buttons** are in the centre: a game to play (`#library-pick`) on the left, "Fetch my games" (a plain form) in the middle, a game to buy (`#wishlist-pick`) on the right, Settings and Log out below.
      The three in a row are a CSS container query on the panel's own width (29.5rem), so the panel stacks them (fetch first) when the neighbours leave it too little room.
      Both picks are JSON calls shown in the one dialog, each with "Pick again". `POST /randomize` answers `{appid, name}` or 404 `no_games` / `none_included`, and there is no page for the result any more.
      With a body `{"folder_ids": [...]}` the pick is limited to those folders (the union), and the 404s are `folder_none_included` (nothing pickable in them) and `folder_not_found` (an id is not the person's).
      The library pick asks to press Apply first when the library has unapplied ticks (it would pick from what the server holds), and fetching from the dialog goes through library.js's unapplied-ticks guard like any other form.
    - **Layout.** Signed in: library | centre | wishlist, as grid classes on `.workspace` (`has-library`, `has-wishlist`) plus `with-wishlist` on `.shell` (the `shell_class` block in `base.html`).
      The side columns are `clamp()` widths so the centre keeps about 430px at 1024px wide. At 60rem and below everything stacks and the page scrolls (the older 52rem rule still applies to pages
      without the panel); each list gets a `max-height` so a long list does not push the others out of sight.
    - **The library column's width is the person's to change** (`js/column-resizer.js`, the `.col-resizer` handle at the end of `.side-column`). One CSS custom property, `--library-width`, on `<html>`
      goes into the grid rule: `clamp(22.5rem, var(--library-width, min(32vw, 30rem)), min(40rem, 40vw))`, so an unset (apart from the floor: 22.5rem is the narrowest at which a library row fits, the default 32vw is lower than that below 1125px wide) column is exactly what it was, and the CSS (not the script) enforces the limits.
      The wishlist column is at most 27vw, so 40vw keeps about a third of the screen for the centre at the widest setting. Drag, or Left/Right (16px, Shift 64px), Home/End, Enter and double click to reset.
      The width is kept in localStorage as `libraryWidth` (pixels; listed in the privacy policy, a test checks that) and is applied by a non-deferred script in the `<head>`, so it never flashes at the old width.
      The handle only exists while the columns are side by side (above 60rem); stacked, the property has no effect. A stored value is clamped when read, so an old or hand-edited one cannot break the layout.
    - **Sorting** (name, price, biggest sale) reorders the rows in the browser, from `data-order`, `data-cents` and `data-off` on each row, so it costs no request. It is not saved.
    - **Two states, no hide.** "Never fetched" (`users.wishlist_fetched_at` is NULL) and "fetched but empty" are different messages; the panel always lists the stored games alphabetically.
    - **Ticks save by themselves** (unlike the library's Apply): changes are collected for 600 ms and sent as ONE `POST /wishlist/ticks`; a fetch or a pick sends them first so the server copy is what the
      person sees, and `pagehide` sends what is left with `keepalive`. A failed save puts the boxes back to what the server holds.
    - **Messages** of the script are all one shared `<dialog>` (`#action-dialog`); every string is a `data-*` attribute of the centre panel (`#main-actions`) or of the aside, and drift tests tie those, the `text.*` keys in the script and the `detail`
      codes of the routers together. The outcome of a fetch is a notice dialog rendered by the server (`wishlist_note` in `index.html`), not the script's. A game name is always put in with `textContent`, never as markup.
    - **No semicolons** in anything a person reads (templates and their `data-*` strings): `tests/unit/test_user_facing_text.py` fails on one.
    - **"Bought"** reloads the page when the library changed and nothing is waiting in the library's Apply, otherwise it says to press Apply first (a reload would lose those ticks).
    - **Prices** are the US store's price at the last fetch (`format_usd`), shown only when known. That is the price *at the last fetch*, which during a sale is the sale price. Steam's answer (recorded by `scripts/probe_prices.py`, 2026-12-12) carries `original_price_in_cents`, `discount_pct` and `active_discounts[].discount_end_date` on `best_purchase_option` only while a game is discounted; `client._sale_of` reads them (and distrusts anything odd, including the compliance flags), `crud.sync_wishlist` stores them in `games.price_original_usd_cents`, `price_discount_pct`, `price_discount_ends_at`, and `steam/pricing.effective_price` decides at render time what is still true: a running sale shows the percent in a pill with the regular price in its title, a sale whose end has passed shows the regular price (the owner's "count the final one ourselves"). A sale that STARTED after the last fetch (or any other price change) is found by the refresh on page open: when a rendered row's price was asked about more than `steam/pricing.PRICE_MAX_AGE` (6 hours) ago, the list carries `data-prices-stale` and `wishlist.js` calls `POST /wishlist/prices` once, after the page is up, so no page view ever waits on Steam. `crud.claim_stale_prices` stamps `games.price_fetched_at` BEFORE the call with the age check inside the UPDATE, which is the whole throttle: one question per game per six hours, shared by everyone who wishlisted it, with no new column and without touching the cooldown of "Fetch my games". A game Steam does not answer for keeps its old price and the new stamp; a failed call puts the old stamps back, so the next page load tries again (the per-address limit of 5 a minute bounds that during an outage). The answer carries every row's price parts and the script updates them in place, silently.
    - **The animations** (`js/motion.js`, tried first in `docs/animation-preview.html`, whose summary box recorded the choices): a counter whose digits roll (`#selected-count`, `#pool-count`, `#game-count`),
      the sequence of a game that was just completed or bought, and the tilt of a refused "Bought". All of it only changes how a change looks; every caller (`library.js`, `wishlist.js`, `folders.js`) checks `window.Motion` and works without it.
      *The sequence:* the server has already said yes; the row's content is squeezed into the middle, a random word of empty letters (the face named by `--word-font` in `library.css`: Ruslan Display, or Oi, both self-hosted with latin and cyrillic; a new face needs its two woff2 files, its OFL text, the `@font-face` pair in `fonts.css`, a line in `NOTICE` and that one value) takes its place, a fill (one of ten directions, chosen at random: four diagonals, four straight, an ink drop from the middle or from both sides)
      runs through the row around the letters, the row vanishes, and only then does the old code move the row to the completed block (or remove it from the wishlist). The words are in `static/words/<lang>/completed.txt` and `bought.txt`, one folder per UI language (`en`, `uk`): the script reads `<html lang>`, takes the part before a dash, and uses the default language's file (`data-words-default-lang` on its tag) when that language has none; capitals of the language's alphabet and spaces only, a test pins it, and a new language needs a folder plus a line in that test's alphabet table;
      a word wider than the row is shrunk to fit. The letters are *hollow to the page*: their inside is filled with a copy of what `body` paints (the wallpaper as `cover`, fixed, plus the theme colour, drawn by an SVG pattern placed at minus the row's viewport offset), because plain `fill: none` showed the half-opaque panel (`--panel-opacity`) and not the wallpaper. *Reduced motion:* counters change at once, the sequence is a still word with a quick fill, a refusal only turns the row red and outlines it. Speed is one constant (`SPEED = 3`, the preview's slider).
      *The tick boxes* of the library and wishlist are masks (`icons/check-box.svg`, `check-tick.svg`) in theme colours with the tick wiped in from the left; they are real checkboxes, so keyboard and forms are unchanged.
      *The folder badge:* a row's folder button is tinted (`data-in-folder`) while its game is in at least one folder. The server renders it (`crud.get_games_in_folders`, one query for the page); `folders.js` asks `GET /games/in-folders` after every successful POST to `/folders*` (one debounced request, so the several places that change memberships need no bookkeeping) and plays the preview's "pop" (`folder-pop`, 0.2 s overshoot, none under reduced motion) on a button whose game just got its first folder.
      The pop is not routed through `motion.js`: it is plain CSS, so it works without that script.
    - **The game card** (`js/game-card.js`, the `game-card-dialog` in `index.html`) opens when a NAME is clicked, in the library and in the wishlist (`.game-name`, a span with `role="button"`).
      *Closing:* Escape, the Close button, or a click outside the card (the dialog element itself is the click target of its backdrop, so the point is compared with the card's box; the press and the release must both be outside, so a text selection that ends outside does not close it).
      *Jump to Completed* (`#jump-completed` in the library bar, `library.js`) scrolls the list only, never the page, so the divider is at the list top; it is hidden while no game is completed, and it switches to "Jump to top" while more completed than open rows are on screen.
      It shows only what the page already holds, so it makes no request: the name, one line (library: in the random pool / unticked / completed, from the SAVED tick; wishlist: candidate for "Next I'm buying" or not, and the
      store price when known) and four links built from the appid: Steam store, SteamDB, PCGamingWiki and ProtonDB. The PCGamingWiki address is its find-by-appid redirect and was NOT checked (no network from the sandbox).
      The links open in a new tab with `noopener noreferrer`, nothing is loaded from those sites, and the privacy policy does not mention them yet (an open owner-side item). The name sits inside the row's `<label>`, so the
      script cancels that click (the name does not tick the game, the rest of the row does).
      Not on the card on purpose: playtime, Steam Deck status, folders (each needs data or a request the page does not have).
    - **The card's data and screen (built):** `GET /games/{appid}/details` (`app/routers/game_details.py`) answers for the person's own library or wishlist games only.
      It reads the shared `game_details` table (`models.GameDetails`, keyed by appid, nothing personal) and, when the row is missing or older than `DETAILS_MAX_AGE_DAYS` (7), asks Steam (`steam/client.get_store_details`: one
      `GetItems` with five flags) and ProtonDB (`get_protondb_tier`, best effort: it never fails the card), then stores and answers. If Steam is down an old copy is served; with no copy the answer is 503 `steam_unavailable`.
      Tag ids are stored; their names live in `steam_tags` (`IStoreService/GetTagList`, one request for all 446, asked again only when an id has no name, at most once a day per process).
      Images are full addresses on Valve's two hosts, which `img-src` allows; links are still never stored. **Unverified:** the screenshot host path (`SCREENSHOT_BASE` + the path Steam sends) was not fetched from here, check it on the first run.
      `js/game-card.js` asks that endpoint when the card opens (a late answer for another game is dropped, images only from the two Valve hosts, text only through `textContent`) and fills a fixed-size dialog:
      cover and badges on the left, name, status, release year, scrollable description, screenshot strip, tags and the four links on the right; Close stays outside the scrolling part.
      A rating the script does not know shows as "no data". The phobia area is not built yet.
    - **The card's look (second version):** the three platform badges (Linux, Mac, Steam Deck) are icons from a sprite (`_icons.html`: `platform_sprite`), and ProtonDB is a pill that links to the game's page there.
      The badge pictures are Icons8 PNGs (`app/static/icons/icons8/`, free licence: visible link in the footer, files not ours to pass on, see `NOTICE`), as CSS masks on `<span>`s
      (`badgeIcon` in `game-card.js`), so one file takes every theme's colours and is never edited. One kind is shown as the picture it is, because the picture IS the information:
      the PEGI marks (`pegi-3` ... `pegi-18`, `pegiMark` in `game-card.js`; PEGI is a trademark of PEGI S.A., see `NOTICE`; an unknown rating falls back to the text pill). `pc.png` is a mask that labels the Metacritic score as the PC version's
      (Steam gives no per-console scores). The "other phobias" pop-up holds rats, ghosts, clowns, dolls and the like (`OTHER_CREATURES` in `doesthedogdie/logic.py`); rabbits and dragons were left out on purpose (the owner's choice), so their pictures are not in the repo. The "other creatures" tracks and the slash are our own vectors in the sprite (`_icons.html`).
      They are generic pictures, not Apple's or Valve's logos: brand logos may not be recoloured or marked, and these have to carry a state. State is never colour alone: a tick (yes) or
      scales (partly) in a disc, a slash (no), a greyed icon (no data), plus the words as a tooltip and hidden text, and a one-line legend. To add a creature: put its PNG (96 px or more) in the folder,
      add its `.gc-glyph[data-glyph=...]` rule and its entry in `WARNINGS` or `CREATURES` (a test keeps names, rules and files the same set).
      The facts under the title (developer, publisher, review summary, DLC, Metacritic, PEGI) and the two player badges are one JSON column, `game_details.info`.
      Developer, publisher, reviews and player modes come from the same `GetItems` answer as the rest. Metacritic, DLC and PEGI come from the store website's
      `appdetails` (`get_store_page`): undocumented, one app per request and rate limited, so it is best effort and a failure keeps what it said before.
      "Lock me in": `user_games.locked_at` (NULL = not locked) plus the tallies `users.promises_kept` / `promises_broken`. `crud.lock_in` is ONE conditional UPDATE that also enforces
      `MAX_LOCKED_GAMES`, so two requests cannot both take the last place. A lock ends by Completed (the ONLY way to keep a promise, counted in `release_kept`), by "Break my promise" (`DELETE /games/{appid}/lock`)
      or by hiding the game / a sync that no longer lists it: all three of those count as broken, and the last two share `crud._break_locks`, which runs in the caller's transaction (`set_hidden` returns the new total as `broken`; a sync passes `broken=` in the `sync_hid` notice's query). While as many games are locked as the limit allows, `POST /randomize` answers 409 `locked_in` with their names;
      a locked game is also out of the pool (`get_user_games(included_only)`, `count_included`) and its tick is kept. The wishlist's pick is not affected.
      The add-ons' NAMES are not in `appdetails` (ids only): the router asks `GetItems` once for the first 50 and stores `page.dlc` (`[{appid, name, image}]`; `image` is the header's real path from `GetItems` assets, because recent apps keep their images in a hash-named folder and the fixed `header.jpg` address answers 404); the DLC pop-up and a DLC's link to
      its base game (`dlc_of_appid`) read that. A row that has a DLC count but no `dlc` key (saved before the list existed, or the name lookup failed) counts as stale, so it is refreshed at its next opening.
      Steam omits what it does not have, and the card then shows no row: no "unknown" lines and no zeros.
      The cover is a tall box. The page tries, in order: the address that worked for this game earlier in the page's life, the fixed library image (`COVER_URL`), the addresses Steam itself names for the game (`cover_more` in the answer,
      from `game_details.cover_paths`), the fixed wide header (`HEADER_URL`), and then shows a "no cover" box. The fixed addresses are not enough: **newer games keep their images in a hash-named folder**
      (`steam/apps/ID/<hash>/library_600x900.jpg` on the asset host, like their screenshots), so both fixed addresses answer 404 for them (seen with app 3768760, `007 First Light`).
      `steam/client.parse_store_details` reads the paths from the item's `assets` (`COVER_ASSET_KEYS`: `library_capsule`, `header`, joined to `asset_url_format` at `${FILENAME}`). **That shape is assumed from the screenshot paths, not recorded:
      run `scripts/probe_game_details.py` for app 3768760 and compare.** A wrong shape reads as "no paths" and the card behaves as before. Migration `c7e3a9d15f82` adds the column and marks every cached row as fetched at the epoch so each is read again once.
      A tall cover fills its box and a wide image is shown whole; which is which is decided by the loaded picture's size, not by its address.
    - **The loading screen:** while a card for a numeric appid loads, `.gc-loading` (the dialog's last child, laid over the whole card up to its border, buttons row included) shows falling characters drawn by `js/matrix-rain.js` on a canvas
      (the same character set as the little loader row of the content-warnings field; a test keeps the two lists equal; colours from the `--matrix-*` tokens, the same in every theme; one still picture under `prefers-reduced-motion`).
      The "gate" in `game-card.js` lifts it when the answer is in (success or failure), the cover is shown or known to be missing, and the first `GATE_THUMBS` screenshots have loaded or failed twice; a timer (`GATE_TIMEOUT_MS`, 8 s)
      and the dialog's `close` event also lift it. The content-warnings field is not waited for. While it is up the dialog has the class `is-loading`: the buttons are `visibility: hidden` (so not focusable either; Esc still closes) and the border light stands still,
      so it starts going round only when the card is ready. The card has one fixed size (`width: min(80rem, ...)`, `height: min(64rem, 100dvh - 2rem)`), so nothing resizes while the answer arrives.
      The heaviest card measured (long text, 14 DLC lines, content warnings open) needs about 54 rem in the left column, so it scrolls only on windows lower than roughly 900 px; the cover's width also follows the window's height (`30dvh`).
    - **Hide on the card:** `#game-card-hide` (library games only) presses the row's own Hide button, so `library.js` does the saving, the counters and the `library:hidden` event (the folders panel listens to it too). The card closes on that event for that appid;
      on a card opened by a pick, the "Pick again" function is then called, so a replacement appears at once. A locked-in game needs a second press (hiding it breaks the promise, server side). If the event does not come in 4 s, the card says so and stays.
    - **The neon theme and the account:** the Konami achievement belongs to the account, the unlocked theme to the browser. When `achievements.js` loads a list that holds `konami`, it calls `AppTheme.grant("neon")` (`theme.js`):
      the theme is added to `unlockedThemes` and to the dropdown without being selected, so a cleared cache or a second device gets it back.
    - **The card on a random pick:** "Pick a game for me" and "Next I'm buying" (`js/wishlist.js`) announce the pick with a cancelable `gamecard:pick` event (appid, name, mode `play` or `buy`, and `again`, the function that picks once more).
      `js/game-card.js` cancels it to say it has shown the pick, and opens the card for that game with a line on top ("You're playing..." / "Next I'm buying") and a "Pick again" button. If nobody cancels it (no card, or no `<dialog>`), wishlist.js
      shows its plain dialog exactly as before, so that dialog and its texts stay. The pick's row is looked up in the library (`#library-panel`) or the wishlist (`#wishlist-panel`) by the tick box's value, because the same game can be in both.
      The screenshots are one row of small pictures (all of them, in Steam's order) with arrows on the sides that appear only where there is more to scroll to; a click opens a second dialog (`game-card-lightbox`) with the picture as large as the screen allows,
      arrows and the keyboard's Left and Right; Escape closes only that dialog. The small copy (`ss_x.600x338.jpg`) is how Steam's own page does it but was **not checked for our host**: a thumbnail that fails falls back to the full image.
    - **Why the card is quicker, and why there is no Redis:** the slow parts are Valve's image files, which we do not serve, so a cache on our side cannot speed them up. What helps is (1) starting the cover from the appid, before the details answer arrives (the script knows both cover addresses, a test keeps them equal to the server's),
      (2) small screenshot copies that load lazily instead of full-size files one at a time, (3) keeping an answer for the life of the page and letting the browser keep it for an hour (`Cache-Control: private, max-age=3600`, `private` because access is per account).
      Not done on purpose: `preconnect` links on page load (they would contact Valve's hosts for everyone who never opens a card). Redis would matter only with several server processes that must share rate limits (see section 5), not for this.
    - **Content warnings (built, 2026-12):** `POST /games/{appid}/content-flags` (`app/routers/content_flags.py`), pressed by the person with the button inside the card's "Content warnings" field; opening a card never asks DoesTheDogDie.
      The server looks the game up by name and Steam's release year (`app/doesthedogdie/client.py`: `GET /items?name&releaseYear`, then `?q=`, then `GET /items/{id}`), `logic.pick_items` takes every video game (type 17) with the same normalised name (roman numerals II to IX read as digits, so "Baldur's Gate III" is "Baldur's Gate 3") and a year within three, at most four of them, because their users create DUPLICATE items for one game with separate votes (Baldur's Gate 3 has at least two, with 21 and 37 spider votes); each is read and the votes are added up (`logic.merge_votes`). A second search (`?q=`) runs only when the first found fewer than two. A lookup is therefore 2 to 6 requests, usually 3,
      and anything doubtful is "no match", stored as rows of 0/0 (one per topic) in the shared `game_content_flags` table (appid, topic id, yes, no, their item id, fetched_at; migration `d9f4b2a7c156`) so it is not asked again. Topic ids: spiders 165, snakes 214; behind the third badge, "other" (`logic.OTHER_CREATURES`): bugs 213, rats and mice 409, sharks 337, crocodiles and alligators 332, each judged on its own and shown in a pop-up. Topics about what happens to a creature ("a dog dies" 153, "a cat dies" 186, "a horse dies" 183, "a bug is killed" 400; cockroaches 432 for bugs) count only as evidence that it IS there, never that it is not, so dogs, cats and horses can be "reported", "disputed" or unknown, never "absent". The badge takes the most worrying state. A stored copy that lacks a topic added since is asked for again (`service.stored_copy`).
      Badges (`logic.badge_state`): no vote at all is "no data" (an earlier threshold of three votes hid the small, real pages of Alone in the Dark 2024), 75% yes or more "reported by users", 25% or less "reported absent", between "disputed"; the tooltip says it in words only ("most users say it appears", "users disagree", ...) and never gives vote counts, because a game can have several items on their site whose votes we add up and a number would look more exact than it is (the counts stay in the answer). A game for which no item was found at all is **"unlisted"** (`ddd_item_id` is NULL on its rows), told apart from "no data" (their page exists, nobody voted): "not found" must not read like "nothing reported". No word says "safe" or "confirmed".
      **Their terms, kept in code:** the feature is off without `DOESTHEDOGDIE_API_KEY` (no button, no request); a copy is trusted for 30 days (`FLAGS_MAX_AGE_DAYS`), an older one is neither shown nor kept (a press also deletes every game's old copies, and `python -m app.doesthedogdie.purge_stale --execute`, run daily, covers quiet periods; `--appid N` / `--all` with `--execute` forget one game or every game on purpose, e.g. after the matching rules changed);
      the server keeps its own cap of 24 requests a minute per process (their limit is 30; a lookup costs 2 to 6), answers 503 `unavailable` instead of waiting when it is used up, and the endpoint has a per-address limit of 10 a minute. The 5,000-a-month limit is not counted: it is roughly a thousand distinct games a month at 3 to 6 requests each.
      Only the game's name and release year leave the server. The credit ("Powered by DoesTheDogDie.com", linked) sits in the field under the badges. The details answer carries `content_flags: {enabled, topics}` (`topics` is null until somebody pressed), and the browser may keep that answer for an hour,
      so after a reload within the hour the button can show again; pressing it is then served from the stored copy without a request to them.
      The loader is a row of random katakana, digits and signs running left to right in M PLUS 1 Code (a 6 KB subset, self-hosted, OFL); with `prefers-reduced-motion` it does not move. When nothing matches, the server logs the first hits it saw (`DoesTheDogDie: no item matched ...`) so a wrong match can be diagnosed.
      **Editions:** Steam names re-releases "<Game> Special Edition" or "<Game> GOTY", which their site lists under the plain name. Only when the full name matches nothing and it contains "Edition" or "GOTY", `logic.without_edition` drops that part (the word before "Edition", or the whole "Game of the Year" phrase) and the lookup searches again (`client._search`), with the same type, name and year rules, so a wrong guess shows as "unlisted" and never as another game's votes. That costs up to two more requests (one search plus its plain query). The same holds for a series prefix that Steam adds and their site leaves out (`logic.SERIES_PREFIXES`, now only "The Dark Pictures Anthology:": "Man of Medan" there; a list and not "everything before the colon", because "Call of Duty: Modern Warfare" must not become "Modern Warfare"; `logic.alternative_names` gives at most two other names, edition first). The name is cleaned before anything is asked (`logic.searchable_name`: no "®", "™", "©", no year in round brackets such as "(2007)"), because their search does not find "Call of Duty®: Modern Warfare®" under that spelling (**not verified from here**: the sandbox cannot reach their site, so the cause is my reading of the report; the rule is harmless if it is wrong). So a lookup is at most ten requests (three names at two searches each, plus up to four item reads); a found name is never searched again. A found name is not searched twice. We do NOT store which name worked: the answer is stored per game for 30 days and shared by everyone, so the only saving would be two requests on a refresh, for a new column (migration, privacy table, export map); revisit if the monthly budget gets tight. **Not verified from here:** the real shape of their answers (the client accepts a bare list or an `items` / `results` wrapper, `topicItemStats` at the top or in `item`) and whether the account's key may use `releaseYear` in the search; run `scripts/probe_ddd.py` once with the real key.
    - **Still planned:** extra badges, listed in `docs/ROADMAP.md` (not here, so the list exists once). The sources were asked by `scripts/probe_game_details.py` and `scripts/probe_ddd.py`; their recorded answers are the shapes the client parses.
      Steam Deck uses Valve's own four categories (Verified, Playable, Unsupported, Unknown); the platinum/gold/silver/bronze/borked scale is ProtonDB's and covers Linux through Proton only, so Mac is just "has a Mac build".
      **DoesTheDogDie (content warnings: spiders, snakes) has terms we must keep:** its free tier is non-commercial, 30 requests a minute and 5,000 a month, with attribution required. What we store from it must be refreshed at least every 30 days.
      We may not copy it into a database of our own as a replacement for the API, may not clone it or get around its limits, may not present its data as verified or as a guarantee (it is made of user votes, and a missing warning does not mean the creature is absent),
      and may not earn money from the project without moving to a paid plan. So the card shows a warning as "reported by users", never "safe", links to their page for the game instead of storing links, credits them, and an unknown game is "no data", not "none".
      **Third probe, creature topics (2026-12-05, `scripts/probe_ddd.py --creature-topics`):** 15 of their 287 topics mention a creature word; none that the words found names bees, bats, birds, crabs, frogs, bears, big cats, dinosaurs, chickens or butterflies. One item answer carries the stats of all topics somebody voted on, so the pop-up costs no extra request.
      **Fourth probe, naming (2026-12-10, `scripts/probe_ddd.py --games ...`, the Call of Duty family and The Long Dark):** their names drop punctuation and numbers vary ("Call of Duty Infinite Warfare" without the colon, "Modern Warfare II" and "III" in Roman numerals next to "Modern Warfare 2" and "3"),
      and the search by name and year is exact, so a name without the colon is found only by the plain search; `normalise` and the two searches together cover it. The 2016 "Modern Warfare Remastered" and the autumn 2026 "Modern Warfare 4" have no page: unlisted, never another game's votes.
      Several pages exist with no votes at all (Infinite Warfare, Modern Warfare II and III): "no data", not "none". The Long Dark's page is dated 2017 and has only a general "does an animal die" topic, not one per animal, so the game page is linked from the badges ("check yourself").
      **The link:** a game's page is `https://www.doesthedogdie.com/media/<item id>` (confirmed by the owner with The Long Dark, 731148). The id is the `ddd_item_id` already stored; the answer carries it as `item` (null when no page was found), and the card links only then.
      **Recorded by the second probe (2026-11-26/28):** video games are item type 17; topic ids are spiders 165, snakes 214, bugs 213, crocodiles 332; an item has no Steam id, so a game is matched by exact name,
      type 17 and a year within ten of Steam's (early-access years differ: Grounded is 2020 there, 2022 on Steam; Subnautica 2014 and 2018; a game released in seasons takes longer still, The Long Dark 2017 to 2026; the two Preys, 2006 and 2017, stay apart), and, only when no exact-name item is in range, a trailing "remake" or "remastered" is ignored in the names within one year (Steam's "Resident Evil 4" is "Resident Evil 4 Remake" there; the year keeps it apart from the 2005 game; the fallback is never tried when the exact name exists, so the 2016 "Modern Warfare Remastered" cannot stand in for the 2019 "Modern Warfare"), and an ambiguous or missing match is "no data". Votes are `yesSum`/`noSum` per topic;
      the badge uses the share of yes votes: under 3 votes is "no data", 75% or more "reported by users", 25% or less "reported absent", between is "disputed", with the counts in the tooltip.
      **Severity is not usable:** every severity count was 0 even for Skyrim's spiders (131 yes, 0 no), so the card shows no severity and no "big spiders" highlight.
      Rows older than 30 days are deleted by an operator command (planned), so nothing stale is ever kept.

**Content warnings (spiders, snakes, ...)** - the "what to store" question is a small, general table, not one column
per creature:

- `content_flag_types(key PK, label)` - e.g. `spiders`, `snakes`; adding a creature is data, not a migration.
- `game_content_flags(appid FK, flag_key FK, level, note, source_url, updated_at)` with primary key (appid, flag_key).
- `level` stores the *meaning*, never a color: `none`, `unavoidable`, `partial` (similar creatures, or only side
  content/DLC), `optional` (can be turned off, e.g. an arachnophobia mode), `unknown`. The mapping to the badge colors
  (green / red / yellow / blue-or-white / grey) lives in the template/CSS, so the palette can change per theme.
- Missing row = unknown. Show "unknown" rather than implying "safe".
- **Who fills it in:** with no accounts there are no admins, so don't build an admin UI. Keep the data in a reviewed file in
  the repo (CSV/JSON) and load it with a small command (`python -m app.import_flags flags.csv`) or a data migration.
  User-submitted corrections would need moderation, i.e. an admin concept - defer that.

## 9. Compliance reality check

Not having passwords removes a lot of obligations, but not all. We store a SteamID, a display name and a list of games
tied to them, which is probably personal data under GDPR-style laws (**not legal advice**). Practically that means:
a privacy policy that says exactly what is stored and which third parties see visitors (Valve's CDN, if hotlinking);
a "delete my data" action (the user's rows and wallpaper; see "Account ID and deleting an account" below); a retention rule for inactive users;
and a short note that the session and theme cookies/localStorage are functional only (no tracking or ads exist today).
Revisit if analytics, ads or donations are added.

**Account ID and deleting an account.** A SteamID and a display name are public, so a deletion request that quotes only those proves nothing:
anyone could have anyone else's data erased. Every user therefore gets an ID of our own (`app/account/account_id.py`: 20 characters, about 100 bits,
shown as `K7M2P-XQ4RT-9HWNB-3DFZC`, no look-alike characters). It is shown only to its owner while signed in, and the privacy policy has to say that it
is what a deletion request must quote when the person can no longer sign in (Steam trouble, a banned or removed Steam account).

- *Stored encrypted, not hashed:* the owner must be able to read it again later. `users.account_id_encrypted` holds a Fernet token made with
  `USER_ID_ENCRYPTION_KEY`, which is separate from `SESSION_SECRET_KEY`: rotating the cookie secret only signs people out, while losing this key makes every
  stored ID unreadable (they could only be re-issued, which defeats the "I already have my ID" promise). Back the key up apart from the database backups.
  A database dump alone does not reveal the IDs; whoever has the app's environment has the key too.
- *Issued at sign-in* (`crud.ensure_account_id`, a conditional UPDATE so two simultaneous first sign-ins cannot overwrite each other), which is also how accounts
  from before the column existed get theirs. A user who has never signed in since has no ID, and so cannot use this route; that is why the migration leaves
  the column empty instead of backfilling (it would need the key at migration time).
- *Lookup is linear:* Fernet tokens are random, so the database cannot be asked which row holds an ID; `crud.find_steamid_by_account_id` decrypts and compares each
  (constant time). That is fine for a manual, rare request; if it must ever be fast, add a keyed-hash (HMAC) column to search on.
  An unreadable token (wrong key) is an error, never "not found": with a wrong key every ID would look unknown.
- *The copy for the person* (`python -m app.account.export`, `app/account/export.py` + `app/account/data_export.py`): a ZIP with `README.txt`, `account.json`, `games.csv` (Excel-ready: BOM, CRLF,
  formula-defusing apostrophe) and the wallpaper if any. A test compares the exported fields with the model columns, so a new column cannot be forgotten. Without arguments it asks for the ID and an e-mail address.
  Saved copies are `<EXPORT_DIR>/<steamid>.zip` (private; replaced by a newer copy); `app.account.cleanup_exports` removes those older than `EXPORT_RETENTION_DAYS` and touches only names of exactly that shape.
  `--email` sends the copy through `app/mailer.py` (SMTP, STARTTLS or SSL, certificate checked; plain SMTP is accepted only for localhost, enforced at start-up) and writes nothing to disk.
  The address is typed by the operator, used once and not kept; the policy says so. **Not yet verified against a real provider** (tested with a fake and a local plain-SMTP server).
- *The other operator commands* (`app/wallpaper/delete.py`, `app/account/show.py`) replace the web admin panel that was considered and rejected: no extra login system, nothing reachable from the internet.
  All commands share `app/account/cli_support.py` (the ID prompt, the lookup and its error messages); `show_account` is read-only and never prints the person's choices.
- *The command:* `python -m app.account.delete --account-id ...` (`app/account/delete.py`) finds the user by that ID alone (never by SteamID), shows what it found, asks for
  "yes" (or `--yes`), deletes the wallpaper file and then the rows (`crud.delete_user`: `folder_games`, `folders`, `user_games`, `user_sessions`, then `users`, one transaction; the shared `games` table stays).
  The file goes first because it is regenerable and, once the rows are gone, nothing could lead back to it; a failure in between is cured by running the command again.
  **There is no `ON DELETE CASCADE`** on `user_games.steamid`, `user_sessions.steamid` or `folders.steamid` (the migrations never added one), so the order in `delete_user` matters and PostgreSQL enforces it (`folder_games`, `folders`, `user_games`, `user_sessions`, then `users`).
- *The settings page* (`routers/account_settings.py`, `templates/settings.html`, tests/api/test_account_settings.py): `GET /settings` for a signed-in person (anyone else is sent to `/`), sent with `Cache-Control: no-store` because it carries the ids of the person's sign-ins.
  A wide panel (`.workspace.settings-page`) with a grid of cards (one column on a phone, two from 40rem, four from 62rem), so it fits a 1280x720 screen without scrolling: library, sessions, wallpaper and deletion share one row. The name and the account ID are **not** here: the main page shows them.
  Cards: the library (when it was last fetched, and the existing `POST /games/refresh`), sessions (how many browsers are logged in; an "Active sessions" button that opens a pop-up, a native `<dialog>` opened by `js/open-dialog.js`; without script the pop-up cannot be opened),
  and the pop-up itself lists `user_sessions`: browser label with "This device" next to it (this browser first, then the others, most recently used first), when it started, last active day, a Sign out button for each other device; signing one out returns to `/settings#sessions`, which reopens the pop-up.
  The pop-up's button row holds `POST /logout/others` ("Log out other devices") next to Close,
  and **delete your account**: `POST /settings/delete` needs the word `delete` typed (compared without case and spaces; a plain form, no script needed; the form field is read by hand from the first 1 KiB of the body because FastAPI's `Form` would add the python-multipart dependency for one field),
  is limited to 5 an hour per address, calls `app.account.erase.erase_account` (the same wallpaper-then-rows deletion as the operator command), clears the session cookie and redirects to `/?notice=account_deleted`, which shows a dialog.
  Other devices stop working by themselves: their cookie names a user that no longer exists. A wrong word changes nothing (`/settings?notice=confirmation_failed`, a dialog).
  Known limit: whoever holds a valid session cookie and knows the word can delete the account; there is no second sign-in with Steam for it. Saved export copies expire on their own (`cleanup_exports`), backups as the policy states.
- *Inactive accounts* (decided: the 30-day notice lives in the privacy policy only, no banner; reconsider if that changes).
  `users.last_seen` (nullable, naive UTC) is refreshed in `routers/common.py: current_steamid` after the cookie is accepted, **at most once a day**: the same query that checks the cookie's `session_version` also returns `last_seen`
  (`crud.get_session_state`), and only a missing or day-old value costs one conditional UPDATE (`crud.touch_last_seen`, `WHERE last_seen IS NULL OR last_seen <= now - 1 day`, so simultaneous requests cannot both write).
  A cookie that is rejected (logged out everywhere) or no cookie at all is not a visit. It is a date, not a visit log; the policy says so, and the export and `app.account.show` include it.
  The migration `b6e3a9d14c58` gave every existing account the date of the migration (not `created_at`: nobody is judged over a period they were never measured in), and a new account starts with its creation time.
  An account with a NULL date (a database moved by an old copy script) is never purged, only counted: unknown is not inactive.
  `python -m app.account.purge_inactive` is a **dry run unless `--execute`**; `--execute` also needs `--notice-published YYYY-MM-DD` at least 30 days in the past and a period of at least 365 days (`--days` below that only previews),
  deletes at most `--limit` (500) accounts per run, longest-inactive first, re-checks each account just before deleting it (the owner may have returned), and removes the same things as `app.account.delete` (wallpaper first, then rows; backups untouched).
  Exit codes: 0 done or dry run, 1 refused by a guard, 2 failed part-way (run again). The command is run by hand on purpose and is not scheduled.
  *Switching it on:* (1) deploy this version (the policy already says "not in effect yet" and the column starts filling); (2) after the first full period has passed, edit the date sentence in `templates/privacy.html` section 7, remove "This is not in effect yet" and its line in
  `tests/api/test_legal.py`, bump `LEGAL_UPDATED`, deploy; (3) wait 30 days; (4) dry run, read the list, then `--execute --notice-published <date of step 2>`. **Not run against a real host;** run for real on PostgreSQL in the sandbox (migration with existing users, dry run, refusal, execution, NULL left alone).
- *Shown to its owner* on the settings page (`templates/settings.html`, `static/js/account-id.js`; it used to be on the main page): small pixel-font text in the accent color with a theme-dependent glow (`--glow`, see DESIGN.md); a click copies it and "COPIED!" is spelled over it for two seconds
  (the clipboard API where the page is on HTTPS, a text-selection fallback otherwise). Checked in a real browser in all three themes and at 320-1280 px. The page that carries it is sent with
  `Cache-Control: no-store` (`routers/pages.py: render_index`) so the browser and any cache keep it out of the back/forward cache and shared caches. The index page also issues the ID
  when it is missing (sessions that predate the column), and if the key cannot read the stored token the page still renders, without the ID, and logs an error (never the ID or the SteamID).
- *Not done yet:* key rotation (a single key today; `cryptography`'s `MultiFernet` would allow old and new keys side by side). Backups still contain a deleted
  user until they expire; the policy must state that period.
- The ID is never logged, and the command does not echo it back.

**Privacy Policy and Terms of Service** (`/privacy`, `/tos`; `routers/legal.py`, `templates/privacy.html`, `templates/tos.html`, linked from the footer of every page, in a new tab so the
"unsaved changes" dialog does not fire). They describe the service as it is today and list what is planned in one place (policy section 12), so a feature going live is a visible edit.
`LEGAL_UPDATED` in `routers/legal.py` is the date shown; change it with every substantive edit. `CONTACT_EMAIL` and `RELEASE_STAGE` are settings (`.env.example`).
`tests/api/test_legal.py` keeps the policy honest: it fails when a database column or table, the session cookie, or a browser-storage key changes without the policy being reread,
and when a template loads anything from another site or a script sets a cookie. **Written by an AI assistant from how the code behaves; it is not legal advice. Have a lawyer who knows
the laws of your country and of your users read both pages before a public launch.**

*Promises the policy makes that the deployment has to keep* (each one is a to-do until it is true):

1. Web-server and application logs are kept at most **30 days**. Built (step 5, not yet run on a real host): Nginx's logs rotate daily and keep 29 days at most (`docker/ops/logrotate.conf`), the access log format has no query strings, uvicorn's own access log is off. One residue: Nginx's *error* log quotes the callback's query string when the app is down at that moment (docs/DEPLOYMENT.md, section 6).
2. Backups keep deleted data for at most **30 days**. Built (step 5, not yet run on a real host): 7 days kept, with a hard limit of 29 in `docker/ops/backup.sh`; a restore must be followed by re-running the deletions that happened since (docs/DEPLOYMENT.md, section 4).
3. Deletion requests are answered within **30 days**.
4. Inactive accounts: the policy (section 7) says an account unused for **12 months** will be deleted, that this is **not in effect yet**, and that it starts only on a date announced there at least **30 days** ahead.
   Built: `users.last_seen` and `python -m app.account.purge_inactive` (see "Inactive accounts" below). Switching it on is a decision, not a deployment: see the checklist there.
5. `CONTACT_EMAIL` is set before launch (without it the pages point to the author's GitHub profile, which is a poor channel for private requests).
6. The hosting provider is described only generically ("a hosting provider ... may be outside your country"); name it and its region if that matters to the people the service is for.

*Open legal points, not decided in the text:* governing law and jurisdiction (the terms do not name any), the operator's legal name and country (the pages say only "an individual who goes by gvneshv"),
the minimum age (13, Steam's own, or higher where the local age of digital consent is higher), whether Valve's Steam Web API terms need anything on the pages, and the Ukrainian translation.

**Valve's rules (kept from the old design notes; review against Valve's current terms before launch):**

- Valve's terms do not allow "Steam" in the product name, so the name is a placeholder: **Videogames Randomizer**.
  It lives in one setting (`site_name` in `app/config.py`, override with the `SITE_NAME` env var) and every template reads it,
  so renaming is a one-line change. Copy elsewhere still says "Steam" where it names the service being connected to; check that wording too.
- The login button must be Valve's official "Sign in through Steam" image, unaltered (no resizing, recoloring or filters).
  Valve offers two sizes: `sits_01.png` (longer, narrower, the full "Sign in through Steam" text) and `sits_02.png` (shorter, broader).
  We use `sits_01.png`, saved as `app/static/img/sits_01.png`; no CSS may target it. The file must be downloaded from Valve itself.
- The footer disclaimer wording is ours, not Valve's.
- Cover art from Valve's CDN: whether storing copies is allowed is an open question (section 7); today nothing is stored.

## 10. Action list

**Before a public launch**

1. Test a real Steam login with the new `return_to` verification (see section 2).
2. PostgreSQL + PgBouncer in production; pool sizes set deliberately; automated backups; run `alembic upgrade head` on deploy.
   **Built in step 5; started once as a whole, on Docker Desktop (Windows 11), where it worked after four fixes (docs/DEPLOYMENT.md, section 9); never on a Linux host:** `docker-compose.prod.yml` (PostgreSQL 17, PgBouncer with `docker/pgbouncer/pgbouncer.prod.ini`
   and credentials written at start-up from `POSTGRES_PASSWORD`, a `migrate` service that runs `alembic upgrade head` before the app starts, and the `backup` service: daily, 7 days kept, `pg_dump` -> `age`
   encryption to a public key -> `rclone` off-site; the Fernet key and the age private key are in no backup). Migrations go to PostgreSQL directly (`MIGRATION_DATABASE_URL`); migrating through PgBouncer has not been tried.
   The restore was practiced with the scripts outside Docker; the first real host must repeat it (docs/DEPLOYMENT.md, sections 4 and 8). Still open: TLS to PostgreSQL/PgBouncer (the hops stay inside Docker networks), an alert when a backup fails (only the healthcheck shows it).
3. Session hardening: ~~`https_only`, explicit `max_age`, per-session revocation, logout as POST~~ done (section 2). Built in step 5: the secrets come from `.env.production`,
   `APP_BASE_URL` is required to be set (use `https://`; that is what turns on the `Secure` flag), and uvicorn runs with `--proxy-headers --forwarded-allow-ips 172.29.250.10`, the fixed address of the Nginx container
   (a test checks the two agree). Trusted: **only** the proxy's address, never `*`, because the rate limits (item 5) identify people by that IP. Measured with real Nginx in front of real uvicorn:
   forged `X-Forwarded-For` headers do not change the bucket (Nginx overwrites the header with `$remote_addr`). The app's own port is not published; only Nginx publishes 80 and 443.
   Still to check on a real host: that Docker passes the real client address through (acceptance check 5 in docs/DEPLOYMENT.md).
4. ~~Sync: bulk upsert, per-user cooldown, cap on concurrent syncs, timeouts and 429 handling with a friendly message.~~ Done (section 5, item 1).
5. Rate limiting: ~~SlowAPI per client IP on login, the login callback, refresh, randomize and Apply (`POST /games/inclusion`)~~ done (`app/ratelimit.py`: 10, 10, 5, 30 and 30 requests per minute).
   A "request" is one press of the button, whatever it carries: Apply sends all pending ticks in one request, so the budget counts presses, not games.
   A request over the limit is refused before the route runs and answered with 429, a themed page for browsers and JSON with `Retry-After` otherwise.
   The counters are in each worker's memory (section 5, item 7), and people behind one address share a budget, so the numbers are generous on purpose.
   Built in step 5: Nginx `limit_req` per IP (10 requests/s, burst 30, answers 429 with its own small page) as the coarse front line, applied to the app's routes and not to `/static`, and the proxy flags from item 3 in the real run command. Still to do: SlowAPI on the wallpaper endpoint once it exists.
   Not limited today, on purpose: the two logout endpoints (each is one cookie clear or one UPDATE, and a person who is signing out is not an abuse case).
   When Apply is refused, `library.js` shows the "couldn't save" dialog and keeps the ticks pending, so nothing is lost.
   A load test must switch the limiter off with `RATELIMIT_ENABLED=false`, because one test machine is one IP; never leave that set in production. `scripts/load_test.py` refuses to run while a limit is active (section 5, "Load test").
6. Nginx: **built in step 5** (`docker/nginx/`; run against real uvicorn, but not in the Docker image): TLS 1.2/1.3 with certificates provided by the operator, HSTS (one year, no `includeSubDomains`, no preload),
   HTTP -> HTTPS redirect with the ACME path kept open, gzip, `/static` served by Nginx itself (`no-cache` with ETags for CSS/JS/images, which have no hashes in their names; one year `immutable` for `/static/fonts/` only),
   `X-Content-Type-Options: nosniff` on static files, its own 429 and 502/503/504 pages while the app's themed 404, 405, 403, 429, 500 and 503 pages pass through (`proxy_intercept_errors off`),
   `/healthz` answering 404 from outside (Docker's healthcheck talks to the app directly), the access log without query strings (`$uri`, no Referer), and the Docker resolver with a variable `proxy_pass`
   so a recreated app container is found within 10 seconds. Not done: HTTP/3, `proxy_cache`.
7. ~~CSRF: Origin check on state-changing requests.~~ Done (section 2).
8. ~~Security headers: CSP, `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options`.~~ Done (`app/security.py`; the policy allows only our own
   origin and no inline scripts or styles, so the three inline `style=` attributes became the existing `inline-form` class).
   `tests/api/test_security.py` scans the templates and scripts, so a change the policy would block fails the test run. **Not checked in a real browser:**
   the policy was checked against the templates and the HTTP responses only, so open every page once with the devtools console visible and look for
   "Refused to ..." messages. To revisit later: `img-src` needs Valve's CDN once covers are hotlinked (section 7), and per-user wallpapers must not
   use an inline `style=` attribute (done: `GET /wallpaper.css`).
9. ~~Privacy policy, terms, footer links.~~ Done (section 9): `/privacy`, `/tos`, the footer, and the guard tests. Delete-my-data: the account ID, its display with click-to-copy and the deletion command exist;
   still to do: self-delete in a settings page, a lawyer's review. Log and backup retention are built (items 2 and 6; docs/DEPLOYMENT.md has the key-backup notes), but unproven until the acceptance checks have run on a real host.
10. ~~Health check~~ `/healthz` done (`routers/health.py`: 200, or 503 when `SELECT 1` through the app's own pool fails; the error goes to the log, not
    the response). **Logging** done: `app/log/setup.py` writes to the terminal and to `LOG_FILE` (default `logs/app.log`, git-ignored; 5 MB x 6 files, UTF-8;
    empty `LOG_FILE=` means terminal only), uvicorn's own loggers included, and the redaction filters sit on the loggers so the file is as clean as the terminal.
    Rotation is per process: with several workers on one file, rollovers can collide (and fail on Windows), so give each process its own file or collect the
    container's console output instead. If the file cannot be opened the app still starts and says so on the console.
    **Database outages:** a connection failure, a dropped connection or a pool timeout answers 503 (a themed page for browsers, JSON with `Retry-After: 30` for scripts) and writes ONE log line
    (class, the driver's first message line, method and path; never the SQL, its parameters or a query string) instead of a traceback per request; `/healthz` logs the same way.
    Other database errors (our own bugs) keep the 500 page and uvicorn's traceback (`app/db/errors.py`).
    In production the app's log goes to the container output (`LOG_FILE=` empty, uvicorn's access log off); Docker caps it by size. The load-test tool is built (step 6; `scripts/load_test.py`, README "Load test", results in section 5); a load test of the *deployed* setup is still open. Still open: structured (JSON) logs and error alerting.

**Before metadata/enrichment** - tables and migration above; a background worker that fetches each game once, slowly,
with status and backoff; HTML sanitizing; hotlink decision implemented.

**Wallpaper** - built (settings card: create, switch default/own, download). The earlier "no download button" decision was reversed by the
owner: the picture is the person's own, and the note beside the button states it is for personal, non-commercial use and that the covers belong
to their rights holders. Still open: run it once against Valve's real CDN (the cover URL pattern is unverified from the sandbox), and check the
production volume is writable by the app's user while the container is read-only (`/data`).

Backups, Nginx log rotation (29 days at most) and the daily `app.account.cleanup_exports` are **built** (step 5, items 2 and 6 above). Their acceptance list is docs/DEPLOYMENT.md, section 8.
CI: `.github/workflows/ci.yml` runs both test suites, pyright, `alembic upgrade` + `alembic check`, and builds the three production images on every push (needs no secrets).

**Later** - the game card (opened by clicking a game name, for the library and the wishlist), content-flag import, translations table, demo mode (needs trustworthy client IPs), Redis if per-user
limits must be exact across workers.

## 11. Code layout

```
app/
  main.py          builds the app: logging, middleware, static files, routers, the themed error pages
  config.py        settings from environment variables, read once at start-up
  mailer.py        the one e-mail the project ever sends (a person's data copy, from the operator command)
  security.py      middleware: security headers (CSP, ...) and the cross-origin check
  ratelimit.py     the SlowAPI limiter and the per-route budgets
  randomizer.py    picks a game; no I/O
  routers/         HTTP layer only: read the request, call db/ and steam/, render a template or redirect
    common.py        Jinja environment and the display-name refresh (needed by more than one router)
    pages.py         index page, random pick
    auth.py          sign in / out with Steam
    library.py       fetch the library (cooldown, concurrency cap), save checklist ticks
    health.py        /healthz for Docker and monitors
    achievements.py  GET /achievements, POST /achievements/seen and /achievements/konami
    legal.py         /tos and /privacy (templates only; the text is in templates/tos.html and privacy.html)
  account/         everything about one person's account
    account_id.py    the account ID: make, encrypt, decrypt, compare;  data_export.py  what a copy of a person's data contains
    delete.py, export.py, show.py, cleanup_exports.py  the operator commands, run as `python -m app.account.<name>`;  cli_support.py  their shared ID prompt and lookup
  log/             logging
    setup.py         console + rotating log file;  filters.py  keeps secrets out of both
  db/              persistence
    session.py       engine, session factory, Base, get_db
    models.py        tables
    errors.py        which database errors mean "unavailable" (-> themed 503, one log line, no traceback), and the one-line summary for the log
    crud.py          queries and writes
  achievements/    the badges: catalogue.py (the data: steps, names, texts, pictures, colour levels) and service.py (counting, awarding, notices; no HTTP)
  steam/           everything that talks to Steam
    client.py        owned games, display name, timeouts, the two error types
    auth.py          OpenID login URL and assertion check
  wallpaper/       collage background (used by routers/wallpaper.py)
    engine.py        rendering;  covers.py  cover downloads;  job.py  the one entry point;  cli.py  developer tool;  storage.py  the file path per user
    delete.py        operator command: delete one person's wallpaper (`python -m app.wallpaper.delete`)
  templates/  static/
tests/             one file per area, in folders by what a test needs (conftest.py and pg_shim.py stay at the top)
  unit/              pure logic: no web server, no database state worth speaking of (account IDs, the renderer, the Steam client, log filters)
  api/               a request through the whole app with TestClient: pages, forms, sessions, security headers, rate limits, the policy pages
  db/                the database layer: crud, connections and pooling, and one file per migration that is worth a test of its own
  ops/               what runs outside a request and what guards the repository: operator commands, exports, purge, logging, deployment files, load test, NOTICE
  (a new test goes where its main subject lives; a file that needs the repository root finds it with `Path(__file__).resolve().parents[2]`)
Dockerfile, .dockerignore      the app image (and, via compose, the `migrate` and `exports-cleanup` services); the ignore file is a whitelist
docker-compose.prod.yml        the production stack; docker-compose.yml is the development database only
docker/nginx/      Nginx image, nginx.conf, conf.d/site.conf, snippets/, the pages Nginx itself answers with
docker/ops/        backup.sh, restore.sh, daily.sh (a tiny scheduler), logrotate.conf, and their image
docker/pgbouncer/ pgbouncer.ini (development) and pgbouncer.prod.ini
.github/workflows/ci.yml       continuous integration
docs/DEPLOYMENT.md             operating the production stack: keys, TLS, backups, restores, acceptance checks
```

Rules that keep it from turning back into a flat pile:

- **Direction of imports:** `routers` -> `db`, `steam`, `randomizer`; `db` and `steam` never import `routers`; `wallpaper` imports `db` only in its command-line tools
  (`cli`, `delete`), and `delete` also uses `account.cli_support` to find the person. `db.crud` uses `account.account_id` for the encryption.
- **Where a new operator command goes:** next to the thing it acts on (`account/` for accounts, `wallpaper/` for wallpapers), run as `python -m app.<package>.<name>`; never as a new top-level file.
  `main.py` is wiring only; a new feature gets a new router file instead of growing `main.py`.
- **Messages to the person are dialogs.** Every notice, error and refusal is a modal `<dialog>` with a "Got it" button, built with the `alert` macro in
  `templates/_dialogs.html`; never an inline paragraph above the buttons and never a one-off style. The server renders it with `open` and
  `static/js/auto-open-dialog.js` turns it into a real modal (and removes `?notice=` from the address once it is dismissed, so a reload does not repeat it);
  dialogs that a script opens after a click (the save-error dialog in `library.js`) use the same macro with `auto_open=false`.
  The folder pop-ups (picker, choosing games, delete) are not messages but questions, so their way out is "Done" or "Cancel" and not "Got it" (a test lists them); a folder *error* is a normal `alert`.
  The status line next to Apply is for progress only (saving, saved, unsaved). Whole-page errors (404, 405, 403, 429, 500, "Steam isn't answering" at login) stay pages.
  `tests/api/test_alerts.py` fails if a template gets an inline message paragraph.
- **Routers do not import each other.** Anything two routers need goes in `routers/common.py`. Tests that stub Steam patch the name
  where it is *used* (e.g. `app.routers.library.get_owned_games`), not where it is defined.
- **When to split further:** `db/crud.py` is one module on purpose and is not split by size (it was ~770 lines with folders, 54 top-level functions and classes, and one `crud.` prefix everywhere).
  A line count alone is not a reason: the file is easy to search, and a split is not free here, because `__init__.py` files hold no re-exports (above), so a `db/crud/` package would
  change every `crud.something` call in the routers, the scripts and the tests, and every place a test patches `app.db.crud`. Split it by domain (users, library, folders, ...) only when
  a real problem shows up: finding things in it gets slow, two people keep editing it at once, or one domain needs to import something the others should not. Until then, new domains
  keep their own clearly marked section at the end of the file (as folders do).
- **Known wrinkle:** `db/crud.py` imports `steam.client.Game` only as a type for the fetched library. If the db layer should not know about
  Steam, change `upsert_owned_games` to take plain `(appid, name)` pairs. Not done in the restructure on purpose: it was meant to move files, not change behavior.

## 12. Achievements

Permanent, tiered badges (`app/achievements/`). `catalogue.py` is the only place that lists them: a family has a counter, a unit for the progress line and steps (`at`, picture, name, text, colour level 1 to 9;
a family with fewer than nine steps spreads them over the scale and always ends on level 9, a one-step badge uses level 4). `service.py` counts (`counters`), decides (`evaluate`, pure), stores (`award`) and describes (`describe`).

- **Stored:** table `user_achievements` (steamid, key, `tier` = highest step held, `earned_at`, `seen_at`), `user_achievement_steps` (one dated row per step ever reached, so the page can show the earlier steps of a badge and when each was reached), `users.cooldown_hits` and `user_games.kept_at`. `award` only ever raises a tier, so un-completing a game or losing wishlist entries never takes a badge away;
  a new tier clears `seen_at`, which is how the page knows to show a notice. Deleting an account removes the rows (`crud.delete_user`); the export lists them (`account/data_export.py`) and the privacy policy names the table.
- **Worked out on read:** `GET /achievements` awards whatever the counters add up to, then lists what is earned (a locked badge is never listed, so its joke stays a surprise). The page asks on load and a moment after any successful write it makes with `fetch`
  (`static/js/achievements.js` wraps `window.fetch` once for that). The price is that a count which crosses a step and falls back between two reads is missed; counted badges are about totals that only grow, so that is accepted.
- **Event badges** are granted where the event happens (`service.grant`): `first_pick` in the library and wishlist picks, `first_folder` in folder creation, `impatient` is `cooldown_hits` reaching 5 (every press of "Fetch my games" inside its cooldown is counted with one atomic UPDATE).
  `konami` is a claim from the browser (`POST /achievements/konami`), sent by `konami.js`; signed out, the claim waits in `localStorage` (`konamiPending`) for the next signed-in page.
- **`rattle`** ("Choking hazard"): a completed game rated PEGI 3 or 7 (`service.YOUNG_PEGI`). The counter `completed_young` reads the ratings already stored in `game_details.info["page"]`, so completions of games whose card was opened count even if they predate the badge.
  For a game with no stored rating, `POST /games/completed` asks the store (`get_store_page`, one call a game, at most `PEGI_LOOKUPS_PER_REQUEST`, waiting at most `PEGI_WAIT_SECONDS`) and awards directly; nothing is cached, and the person's completion never fails because of it.
  Nobody who holds the badge costs a call. A game completed before the badge existed whose card was never opened is noticed only if it is completed again.
- **Honour:** `chosen_one` ("The Chosen One") comes from `refresh`: `CHOSEN_ONE_KEPT_PROMISES` (200, our reading of "all challenges beaten") kept, none broken, no betrayal. `dishonor` ("Et tu, Brute?") comes from `service.dishonour`,
  called by `POST /games/completed` when `crud.take_back_kept` finds a completion that was a kept promise (`user_games.kept_at`, set by `crud.release_kept`) being un-completed; the mark is cleared so one promise is one betrayal.
  `deceived` ("I was the more deceived") is granted by `dishonour` only to someone who already holds `chosen_one`. Honour cannot be earned after a betrayal; a betrayal can follow honour. Completions made before `kept_at` existed are not remembered, so they cannot be betrayed.
- **Pictures:** one-colour PNGs in `static/icons/icons8/`, drawn as a CSS mask and tinted by `--tier-1` to `--tier-9` (`themes.css`, `DESIGN.md`). A test requires the files in that folder to be exactly the ones something uses.
- **The page:** a strip of round tiles under the buttons (hidden until one is earned); a tile opens a small dialog with the name, text, the step and, for a counted family, the next step and a bar toward it (the next step only).
  The dialog shows when the step was reached and, for a badge with several steps, arrows to the steps already reached (never a locked one; the bar is only on the current step).
  Notices are toasts: badges that arrive together are ONE toast with their names, a single badge is a small card with the name as a header and the description under it; marked seen as soon as they are queued.

## 13. Interface languages

- **Text** lives in `app/i18n/en/` and `uk/`, one file per area (`landing.json` holds the `landing.*` keys): flat `"area.name": "text"` pairs, plain text only, edited by hand. Both languages carry the same keys and `{placeholders}`, and the templates use exactly those keys (tests).
- **Templates** call `t("key", name=value)` (`routers/common.language_context`). The result is escaped; a link is passed in as a value built by the template.
  A macro imported from another file has no `t` unless imported `with context`.
- **Which language:** the `lang` cookie (set only by the header's `EN | UA` switch, `routers/language.py`), else the browser's `Accept-Language`, else English. The same code goes into `<html lang>`, which also picks the animation word lists.
- **Translated so far:** the header, the footer and the landing page. Still English: the signed-in app, settings, dialogs, error pages, server and script messages, achievements.
- **English on purpose:** the Terms of Service, the Privacy Policy (`<main lang="en">`), the footer's trademark notice, and text that comes from Steam.
- No plural rules yet: nothing translated so far counts anything. Ukrainian needs three forms, to be added with the first counted string.

