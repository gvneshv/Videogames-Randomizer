# Videogames Randomizer

Log in with Steam, fetch your library and wishlist, decide which games may be picked, and let the app pick one at random.
Games are persisted in PostgreSQL (behind PgBouncer), in development as well as in production. The code is FastAPI + SQLAlchemy 2 + Alembic, managed with Poetry (Python 3.11+).

## What it does

- **Library.** "Fetch my games" reads your Steam library once. Each game has an *Included* tick (may be picked) and a *Completed* tick. Re-fetching never resets your ticks; only newly bought games get the defaults.
  Search, select/deselect all and **Apply** (one request saves every change). A game can be hidden; hiding keeps its wishlist and folder memberships.
- **Random pick.** One button picks among the included games that are not completed. **Lock me in** is the promise mode: pick a game and the app keeps count of promises kept and broken
  (hiding the game, losing it from your Steam library or pressing "Break my promise" breaks it; completing it keeps it). Only one game can be locked at a time for now.
- **Achievements.** Permanent, tiered badges for promises kept and broken, games completed, library and wishlist size, years with the app, honour and dishonour (keep your promises, or take one back) and a few jokes. They appear under the main buttons once earned;
  click one for its text, when you got it, the steps you passed on the way (arrows) and how far the next step is. Details: `docs/ARCHITECTURE.md`, "Achievements".
- **Wishlist.** Your Steam wishlist with sale information, its own ticks, pick and "Bought" buttons, and animated counters.
- **Folders.** Your own named groups of games, with a pop-up to add games. A pick limited to folders only narrows the usual pool, it never widens it.
- **Game card.** Click a game: cover, platform badges, Steam Deck status and ProtonDB tier, Metacritic (the PC score that Steam gives, marked with a PC pictogram), PEGI rating (shown as the official-style mark),
  DLC and links to outside references. Optional content warnings (shown only when `DOESTHEDOGDIE_API_KEY` is set) come from DoesTheDogDie.com (spiders, snakes and other phobias, for example ghosts, clowns, dolls and mannequins),
  cached for 30 days because their terms limit how long we may keep them.
  The card shows falling characters while it loads and has a Hide button; a game hidden from a random pick is replaced by a new pick at once.
- **Look.** Three colour themes (`midnight` dark, `console` light, and a secret `neon` unlocked by the Konami code), a per-user collage wallpaper made from your covers, animated counters and row animations
  (they respect "reduce motion"), and a landing page for signed-out visitors.
- **Account.** Settings page with the account ID, signed-in devices (sessions) you can end, a copy of your data and self-service deletion. The Terms of Service and Privacy Policy are served at `/tos` and `/privacy`.

What is planned and what is only an idea is listed once, in order, in `docs/ROADMAP.md`.

## Where to read next

| File | What it holds |
|---|---|
| `docs/ARCHITECTURE.md` | how it works and why: login, cost of a request, storage, scaling, data model, compliance, code layout and the rules that keep it tidy. Start here before changing code |
| `docs/DESIGN.md` | colour palettes of the three themes, contrast measurements and the score tokens |
| `docs/DEPLOYMENT.md` | operating the production stack: keys, TLS, backups, restores, acceptance checks |
| `docs/LOCAL_DOCKER_TEST.md` | trying the production stack on a laptop |
| `docs/ROADMAP.md` | what is next, and the small known problems |
| `NOTICE` | third-party licences: fonts, libraries, the Icons8 pictures and trademark remarks |

## Setup

About 15 minutes on a clean machine. Commands come in two forms: **PowerShell** (Windows 11) and **bash** (Linux, tried on Ubuntu). Run everything from the project folder unless it says otherwise.

### 1. Install the tools (once)

You need Python 3.11+, Git, Poetry and Docker. Check what you already have:

```
python3 --version        # Windows: py --version     (3.11 or newer)
git --version
poetry --version         # 2.x
docker compose version   # v2 or newer
```

Install what is missing:

| Tool | Windows (PowerShell) | Ubuntu (bash) |
|---|---|---|
| Python 3.11+ and Git | `winget install Python.Python.3.12 Git.Git` | `sudo apt install python3 python3-venv git` |
| Poetry (through pipx) | `py -m pip install --user pipx` then `py -m pipx ensurepath`, **open a new terminal**, then `pipx install poetry` | `sudo apt install pipx` then `pipx ensurepath`, **open a new terminal**, then `pipx install poetry` |
| Docker | Docker Desktop | Docker Engine with the Compose plugin ([install guide](https://docs.docker.com/engine/install/ubuntu/)), then `sudo usermod -aG docker $USER` and **log out and in again**. **Not the snap package** (`snap install docker`): it blocks this stack's containers, see `docs/LOCAL_DOCKER_TEST.md` |

- Ubuntu older than 22.04 ships Python older than 3.11: install a newer one (deadsnakes PPA, `pyenv` or `uv`) before Poetry.
- Poetry's official installer (`curl -sSL https://install.python-poetry.org | python3 -`) works instead of pipx.
- Docker Desktop for Linux also works but is a heavier install (my advice, not a measurement). With Docker Engine, `docker ps` must work without `sudo`; that is what the `usermod` line is for.
- The project's lock file was written by Poetry 2.4.3; any 2.x works.

### 2. Get the code and install the dependencies

```
git clone https://github.com/gvneshv/videogames-randomizer.git
cd videogames-randomizer
poetry config virtualenvs.in-project true     # optional: keep the virtual environment in ./.venv (easy to find and delete)
poetry install
```

`poetry install` creates the virtual environment and installs everything into it.

### 3. Use the virtual environment

Two ways, pick one. Both end with the same Python.

- **Prefix every command with `poetry run`** (nothing to activate; this is what the rest of this README does): `poetry run pytest`.
- **Activate it once per terminal** and drop the prefix (`pytest`, `alembic upgrade head`, `uvicorn app.main:app --reload`):

  ```
  # bash
  eval "$(poetry env activate)"          # or, with the in-project setting above:  source .venv/bin/activate
  # PowerShell
  Invoke-Expression (poetry env activate)    # or:  .venv\Scripts\Activate.ps1
  # both
  deactivate                              # leave it again
  ```

  (`poetry env activate` only prints the activation command; `eval` / `Invoke-Expression` runs it. Poetry 1.x had `poetry shell` instead; Poetry 2 does not by default.)

### 4. Configure

Get a free Steam Web API key (needs a Steam account with a phone number attached): https://steamcommunity.com/dev/apikey

```
cp .env.example .env              # PowerShell: Copy-Item .env.example .env
```

Open `.env` in an editor and fill in:

| Key | What to put there |
|---|---|
| `STEAM_API_KEY` | the key from above |
| `SESSION_SECRET_KEY` | `python3 -c "import secrets; print(secrets.token_hex(32))"` (Windows: `py -c ...`) |
| `USER_ID_ENCRYPTION_KEY` | `poetry run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. The app will not start without a valid one; keep a backup, because losing it makes every stored account ID unreadable |
| `DOESTHEDOGDIE_API_KEY` | optional: a key from DoesTheDogDie.com (non-commercial free tier). Empty hides the card's content warnings (spiders, snakes, other phobias) |
| `APP_BASE_URL` | leave `http://localhost:8000` for local development |
| `CONTACT_EMAIL` | optional while developing; set it before launch: the privacy policy and the terms give it for questions and deletion requests |
| `DATABASE_URL`, `MIGRATION_DATABASE_URL` | the example values already match `docker-compose.yml` (see "The local database" below). Keep `127.0.0.1` as the host: on Windows `localhost` is tried as IPv6 first, which Docker does not serve, and every new connection then waits ~2 s |

If a value is missing, the application stops at start-up and names it; it also says when the `.env` file itself is missing (usually: the command was run from another folder).

### 5. Start the database, create the tables, run

```
docker compose up -d --wait                # PostgreSQL + PgBouncer; the first start downloads the images
poetry run alembic upgrade head            # create the tables (uses MIGRATION_DATABASE_URL, the direct PostgreSQL port)
poetry run uvicorn app.main:app --reload   # run the app
```

Open http://localhost:8000 and click "Log in through Steam". Use exactly the address in `APP_BASE_URL`: POST requests (Fetch, Randomize, Apply, log out) are refused with a 403 when the browser's origin differs, so `http://127.0.0.1:8000` does not work while `APP_BASE_URL` says `localhost`.

## Logs

The app logs to the terminal and to `logs/app.log` (rotated at 5 MB, five old files kept; both paths are git-ignored).
Search it with `Select-String -Path logs\app.log -Pattern "ERROR"` in PowerShell or `grep ERROR logs/app.log`; an unexpected error shows up as an `ERROR ... Exception in ASGI application` line followed by its traceback.
Change the place with `LOG_FILE` and the detail with `LOG_LEVEL` in `.env` (see `.env.example`); `LOG_FILE=` with no value switches the file off.

## The local database

`docker-compose.yml` runs PostgreSQL and, in front of it, PgBouncer in transaction-pooling mode, the way production is meant to run.
The ports are published on 127.0.0.1 only and the passwords are throwaway.

| What | Port | Used by |
|---|---|---|
| PgBouncer | 6432 | the app (`DATABASE_URL`) |
| PostgreSQL itself | 5432 | `alembic` (`MIGRATION_DATABASE_URL`), the test run, the copy script below |

Schema changes and bulk jobs go to PostgreSQL directly because they are administration work, not traffic.

```
docker compose ps         # both should say "healthy"
docker compose logs -f pgbouncer
docker compose down       # stop; the data stays in the `pgdata` volume
docker compose down -v    # stop AND delete the data (start from scratch)
```

PgBouncer's own settings are in `docker/pgbouncer/pgbouncer.ini`. The pool sizes of the app (`DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT_SECONDS`) are explained in `.env.example`.

### Moving an existing SQLite database to PostgreSQL

Only needed once, if you have a `gamepicker.db` with data you want to keep (the library, your included/excluded ticks, the login version).
If you do not care about the data, skip this: log in again and press "Fetch my games".

```
docker compose up -d --wait
poetry run alembic upgrade head
poetry run python scripts/copy_sqlite_to_postgres.py --source ./gamepicker.db --target postgresql+psycopg://gamepicker:gamepicker@127.0.0.1:5432/gamepicker
```

The script copies every table in one transaction, refuses to write into tables that already have rows, and compares row counts at the end.
It only reads the SQLite file, so that file stays as a backup. Read the docstring at the top of `scripts/copy_sqlite_to_postgres.py` for the details.
Then point `DATABASE_URL` in `.env` at PostgreSQL (the example values above) and start the app.

### SQLite (optional, for throwaway runs)

SQLite still works: set `DATABASE_URL=sqlite:///./gamepicker.db` and run `alembic upgrade head`; no Docker is needed.
Do not develop on it: it accepts things PostgreSQL rejects (timestamps with time zones were stored wrongly on PostgreSQL for exactly this reason,
see `docs/ARCHITECTURE.md`, section 6).
The test suite itself uses in-memory SQLite by default because that is fast; `scripts/check.ps1` (Windows) or `scripts/check.sh` (Linux) runs it on PostgreSQL as well.

## Known limitations (by design)

- **Private/friends-only profiles return no games.** Steam's
  `GetOwnedGames` endpoint only returns data if the account's "game details"
  privacy setting is Public. There's no API-level way around this, and an empty answer is also what an account with no games gives, so the app treats both the same.
- **Metacritic is the PC score only.** Steam's store data carries no per-console scores, and scraping Metacritic is not acceptable here, so the card says "PC" next to the number.
- **PEGI is stored per game when its card is opened**, not for the whole library, so the library cannot be searched by age rating.
- **Content warnings are user votes** from DoesTheDogDie.com, shown as "reported by users" or "reported absent", never as confirmed or safe (their terms forbid it).
- **Rate limits are per IP address and per worker process.** Login, its
  callback, `/games/refresh` (the one "Fetch my games", library and wishlist together), `/randomize`, the library's Apply button and the
  wishlist's ticks, pick and "Bought" buttons answer 429 when pressed too often (see `app/ratelimit.py` for the numbers). Behind Nginx, uvicorn must
  run with `--proxy-headers --forwarded-allow-ips <Nginx address>`, or every
  visitor looks like the same address.
- **Games are keyed by Steam appid, not name** — this is deliberate, since
  it's what actually distinguishes a remaster/remake from the original when
  they share a display name.
- **Re-syncing your library preserves your flags.** Running "Fetch my
  games" again never resets `completed` or `included_in_random` on games
  you already have — only newly-purchased games get the defaults.

## Deleting a user's data (GDPR)

Every user has an account ID (shown only to them, on the settings page; see `docs/ARCHITECTURE.md`, section 9) that proves the request comes from the account's owner.
A signed-in person can also delete their own account on the settings page (they type a confirmation word); the commands below are for someone who can no longer sign in.
With the ID the person sends, run from the project root with the app's `.env`:

```
poetry run python -m app.account.delete --account-id K7M2P-XQ4RT-9HWNB-3DFZC
```

It shows what it found, asks for confirmation (`--yes` skips that) and removes the user, their games and their wallpaper.
Never delete by SteamID or display name: both are public. The command does not touch backups. Exit code 0 means deleted; if it reports a failure part-way, run it again.

## Giving a user a copy of their data (GDPR)

When someone asks what we hold about them, they send their account ID (same rule as for deletion: never SteamID or display name). From the project root with the app's `.env`:

```
poetry run python -m app.account.export
```

It asks for the ID (so it stays out of your shell history), then for an e-mail address; leave that empty to just save the file. For scripting, pass `--account-id ...` (nothing is asked then), and
`--email person@example.com` to send, or `--out PATH` to choose the file.

- Saved copies go to `EXPORT_DIR` (default `exports/`, private to you) as `<steamid>.zip`; a newer copy replaces the older one.
- `python -m app.account.cleanup_exports` deletes copies older than `EXPORT_RETENTION_DAYS` (7); `--dry-run` only lists them. Schedule it daily. It touches only files named `<17 digits>.zip`.
- `--email` needs the `SMTP_*` settings (see `.env.example`). The copy is sent as an attachment and never written to disk. Check the address is the one the person gave you: we hold none and cannot verify it.

The ZIP (readable by its owner only; an `--out` file is never overwritten) contains:

- `README.txt` explains every field in plain words;
- `account.json` is the same data for programs (exact, nothing escaped or altered);
- `games.csv` opens directly in Excel (UTF-8 with BOM, so Cyrillic and similar show correctly; cells that start with `= + - @` get a leading apostrophe so a game name cannot run as a formula);
- `wallpaper.jpg` if one exists.

It contains only that person's own data, never anyone else's. Send the file by a secure channel, not by plain email. Exit code 0 means written.

## Other operator commands

All of them except `purge_inactive` (which acts on many accounts at once) identify the person by account ID only, ask for it when `--account-id` is left out, and print the SteamID of the account they acted on.

| Command | What it does |
| --- | --- |
| `python -m app.account.delete` | deletes the user, their games and their wallpaper (asks for confirmation; `--yes` skips it) |
| `python -m app.wallpaper.delete` | deletes the wallpaper only; the account and library stay |
| `python -m app.account.show` | read-only: SteamID, display name, dates and the whole library (no choices, no ID), to compare with what the requester says; `--no-games` hides the list |
| `python -m app.account.export` | a copy of the data as a ZIP, saved or e-mailed (above) |
| `python -m app.account.cleanup_exports` | deletes old saved copies (above) |
| `python -m app.doesthedogdie.purge_stale` | dry run by default: counts the stored DoesTheDogDie answers older than 30 days; `--execute` deletes them (run it daily, their terms limit how long we keep them); `--appid N` / `--all` delete one game's / every game's answers regardless of age |
| `python -m app.account.purge_inactive` | dry run by default: lists accounts unused for 12 months; `--execute --notice-published YYYY-MM-DD` deletes them (needs a 30-day-old notice); not in effect yet |

Their output is personal data: do not paste it into tickets or chats.

## Privacy Policy and Terms of Service

`/privacy` and `/tos` are linked from the footer of every page. The text is in `app/templates/privacy.html` and `tos.html`; change the date in `app/routers/legal.py` when you change it in a way a reader would care about.
`tests/api/test_legal.py` fails when the stored data, the cookie or the browser storage change without the policy being reread. The pages are a draft written from how the code behaves, not legal advice:
see `docs/ARCHITECTURE.md`, section 9, for the promises they make that the deployment must keep and for the points that are still open. `RELEASE_STAGE` (default "Beta") is the label in the footer.

## Site name

The name shown in the header, titles and footer is the `SITE_NAME` setting (default "Videogames Randomizer"); set it in `.env` to change it.

## Wallpaper

Signed-in users create their own collage background in Settings, under "Wallpaper": create it (always 4K, once a day), switch between it
and the default background, or download it. It is stored under `MEDIA_DIR` (`/data/media` in production) and is not in the backups; it is
made from the covers of all the games in the library, downloaded from Steam's CDN by the server at that moment. The same builder is a command-line tool,
`app/wallpaper/engine.py`, `covers.py` and `job.py`; try it on your own library:

    poetry run python -m app.wallpaper.cli --steamid <your SteamID> --size 3840x2160 --out wallpaper.jpg

## Frontend assets

Everything the browser loads from `/static` lives in `app/static/` (the app must be started from the project root, since the path is relative):

- `css/themes.css` - the three color themes (`midnight`, `console`, `neon`) as CSS custom properties.
  Colors and contrast measurements are documented in `docs/DESIGN.md` (the color palettes); change both together.
- `css/app.css`, `css/library.css`, `css/folders.css` - layout and components; they contain no literal colors.
- `css/fonts.css`, `css/landing.css` - the `@font-face` rules, and the signed-out landing page.
- `js/theme.js` - the Dark / Light / Neon mode switch in the header (saved in `localStorage`, falls back to the OS light/dark preference).
- `js/konami.js` - easter egg: the Konami code unlocks the secret `neon` theme.
- `js/auto-open-dialog.js` - opens the server-rendered message dialog as a modal. Every message on the site is a dialog with a "Got it" button, built with the
  `alert` macro in `app/templates/_dialogs.html`; add new messages the same way, not as inline text.
- `js/open-dialog.js` - opens the dialogs a button asks for (settings lists, pop-ups) and closes the wide ones when the backdrop is clicked.
- `js/achievements.js` - the achievements strip, its dialog and the toast;  `js/konami.js` - the secret code.
- `js/library.js` - the library checklist: search, select/deselect all, tick/untick games, then **Apply** saves all changes in one request; also the promise tally.
- `js/wishlist.js` - the same for the wishlist (ticks, pick, "Bought").
- `js/folders.js` - the Folders panel under the library, the folder button on each library row and the pop-ups behind them (make, rename, delete, add games).
- `js/game-card.js` - the game card: it asks `GET /games/<appid>/details` and, only when the person presses the button, `POST /games/<appid>/content-flags`, and draws the answer (covers, badges, Metacritic, PEGI mark, DLC, phobia warnings).
- `js/motion.js` - the row and counter animations, driven by the word lists in `words/<lang>/` (`completed.txt`, `bought.txt`; yours to edit, never overwritten by the app).
- `js/column-resizer.js`, `js/search-clear.js`, `js/account-id.js`, `js/wallpaper-form.js` - small helpers for the column divider, the search box's clear button, the account ID reveal and the wallpaper form.
- `icons/` - the licence text of the Lucide icons (inlined by `app/templates/_icons.html`), the two tick-box masks, and `icons8/`, the game card's and the content warnings' pictures (see `NOTICE`: not covered by this project's licence). Most are used as CSS masks so the theme can recolour them;
  the PEGI marks are shown as the coloured pictures they are. A test (`tests/api/test_folders_page.py`) fails when a file is unused or a name has no file.
- `img/` - images: `brush-title.png`, `brush-toggle.png` and `apple-touch-icon.png` used by the landing page and the header, and the ones you add yourself: `shuffle.png` (favicon) and Valve's unaltered `sits_01.png` sign-in button.
- `fonts/` - self-hosted Exo 2, Inter, Press Start 2P, Ruslan Display, Oi, and the three tagline candidates Great Vibes, Marck Script and Rampart One (latin + cyrillic), and a cut of M PLUS 1 Code, SIL OFL 1.1.
  The landing tagline's face and size are the two `--tagline-*` tokens at the top of `css/landing.css`; once one is chosen, the other two can be removed (files, `@font-face`, `NOTICE`, the test).
  Keep the `OFL-*.txt` files next to the fonts.
- `docs/theme-preview.html` is a standalone page (not served by the app) for trying palettes and fonts in a browser.
- `docs/animation-preview.html` is a standalone page (not served by the app) that was used to choose the row and counter animations (speed, intensity, direction, reduced motion) in the real themes; the chosen ones live in `app/static/js/motion.js`.

When the app sits behind Nginx, `/static/` can be served directly by Nginx from `app/static/`.

## Production

`docker-compose.prod.yml` runs the whole stack on one Linux host: Nginx (TLS, static files, a per-IP limit, error pages) -> the app (uvicorn with `--proxy-headers`, trusting only Nginx's fixed address)
-> PgBouncer -> PostgreSQL, plus migrations on every deploy, daily encrypted off-site backups (7 days kept), daily log rotation (Nginx logs, 29 days at most) and a daily clean-up of data copies.
It needs two secret files made from `.env.production.example` and `.env.backup.example`. **Read `docs/DEPLOYMENT.md` before the first start:** it explains the keys (losing the Fernet key is not recoverable),
TLS, how to practice a restore, and the acceptance checks to run, because it has been started as a whole only on laptops (Windows 11 with Docker Desktop; Ubuntu with Docker Desktop for Linux and with Docker Engine), never on a real server.
To try it on a Windows or Linux laptop before there is a server, follow `docs/LOCAL_DOCKER_TEST.md` (self-signed certificate, a local folder instead of off-site storage, every check in PowerShell and bash).

```
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build
```

## Developer scripts

`scripts/` holds tools that are not part of the app: `check.ps1` / `check.sh` (the pre-commit check above), `load_test.py` and `db_latency.py` (below), `copy_sqlite_to_postgres.py` and `reset_scratch_database.py` (databases),
and the `probe_*.py` scripts, which call the real Steam and DoesTheDogDie endpoints once and print what came back, so that the code is written from recorded answers and not from guesses.
Each has a docstring at the top that says what it needs and what it does.

## Load test

`scripts/load_test.py` simulates people using the library page, "Pick a random game" and "Apply", and prints one table per action (requests, errors, median and 95th/99th percentile times).
It does not use Docker for the app: it needs the development database (`docker compose up -d`), the app started by hand with the rate limits **off**, and fake users it makes and removes itself.
It never calls Steam. Two terminal windows, both in the project root:

```
# window 1: schema and fake users (100 people with 1500 games each; the database is the one in your .env)
poetry run alembic upgrade head
poetry run python -m scripts.load_test seed --users 100 --games 1500

# window 2: the server, rate limits off (one test machine is one IP address, so the per-IP limits would answer 429)
# bash (Linux; two workers are fine):
RATELIMIT_ENABLED=false poetry run uvicorn app.main:app --no-access-log --workers 2
# PowerShell (Windows; keep ONE worker, a second one crashed at start-up there):
$env:RATELIMIT_ENABLED = "false"
poetry run uvicorn app.main:app --no-access-log

# window 1 again: climb, do not start at 50 (see docs/LOCAL_DOCKER_TEST.md, section 9): one person, then more, and find where the 95th percentile jumps
poetry run python -m scripts.load_test run --users 1 --duration 20
poetry run python -m scripts.load_test run --users 15 --duration 30
poetry run python -m scripts.load_test run --users 50 --duration 60

# then remove everything the seed made
poetry run python -m scripts.load_test cleanup
```

Before it starts, `run` checks that the server answers, that no rate limit is active and that a forged login is accepted, and refuses otherwise (exit code 2), so a forgotten switch cannot give a flattering report.
`--max-error-rate` and `--max-p95-ms` turn the report into a pass/fail exit code. `--users` must not exceed what you seeded (the report says so when it does). It refuses any target or database that is not on this machine.
The fake users use SteamIDs that cannot belong to a real account and the marker name `LOADTEST`; `cleanup` deletes only those and the fake games, never anything else, even in a database that also holds real people.
If the table shows a fine median but a very slow tail, run `poetry run python -m scripts.db_latency` first: it times opening a database connection apart from running a query, which separates "the path to the database is slow" from "the application is slow".
Read the numbers as a comparison between settings (pool sizes, workers) and as a way to find breakage, not as a promise: the generator and the server share one machine. Details: the docstring of the script and `docs/ARCHITECTURE.md`, section 5.

## Database migrations

Whenever `app/db/models.py` changes:
```
poetry run alembic revision --autogenerate -m "describe the change"
poetry run alembic upgrade head
```
Always review the autogenerated migration file before applying it —
autogenerate doesn't catch everything (e.g. some column renames look like a
drop + add).

## Testing

```
poetry run pytest
```

Every push also runs the same checks on GitHub (`.github/workflows/ci.yml`: both test runs, pyright, migrations, and a build of the production images); it needs no secrets.

Before committing, run the whole pre-commit check: the tests on SQLite and on PostgreSQL, the type check, migrations that apply to an empty
PostgreSQL database and match the models, and an import of the app:

```
pwsh scripts/check.ps1        # Windows (PowerShell 7)
bash scripts/check.sh         # Linux / macOS
```

It starts the PostgreSQL container if needed (Docker must be running); `-SkipPostgres` (`--skip-postgres` in the bash version) skips everything that needs a server, `-SkipTypes` (`--skip-types`) skips pyright, and `-SkipSqlite` (`--skip-sqlite`) skips the SQLite run.
The type-check step needs pyright in the project environment (`poetry add --group dev pyright`); without it that step is skipped with a warning.

To run only the test suite on PostgreSQL (use port 5432, not PgBouncer's; it works in a separate `gamepicker_test` database, never in `gamepicker`):

```
# bash
PG_TEST_URL="postgresql+psycopg://gamepicker:gamepicker@127.0.0.1:5432/gamepicker" poetry run pytest -p tests.pg_shim
# PowerShell
$env:PG_TEST_URL = "postgresql+psycopg://gamepicker:gamepicker@127.0.0.1:5432/gamepicker"
poetry run pytest -p tests.pg_shim
Remove-Item Env:PG_TEST_URL
```

Covers the randomizer, all DB/crud logic (idempotent upserts, flag
preservation on re-sync, included/excluded filtering, batch include/exclude)
the HTTP endpoints for the library checklist against an in-memory
SQLite DB, and the wallpaper renderer/cover downloader (synthetic images and a
mocked HTTP transport, so no network). The browser-side JavaScript has no browser test run: static "pin" tests read the files and fail when a rule the code relies on disappears (they collapse whitespace first, so Prettier's wrapping does not matter).
The Steam OpenID handshake itself still requires a live Steam login and browser redirect, so that part needs manual testing locally. Neither Firefox nor Safari has been tried; see `docs/ROADMAP.md`.

The tests live in `tests/unit` (pure logic), `tests/api` (a request through the whole app), `tests/db` (the database layer and the migrations) and `tests/ops` (operator commands, deployment files, NOTICE).
A new test goes where its main subject lives. Rules for new code are in `docs/ARCHITECTURE.md`, section 11.

## License

Proprietary: all rights reserved (see `LICENSE`). Third-party fonts and libraries stay under their own licences, listed in `NOTICE`.
The list is guarded by `tests/ops/test_notice.py`: adding a dependency without naming it in `NOTICE` fails the suite.