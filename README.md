# Videogames Randomizer (MVP slice 4)

Log in with Steam, fetch your owned games, choose which ones may be picked, get one picked at random.
Games are persisted in a real database (SQLite by default, Postgres-ready).

## What this does NOT do yet

No cover art/trailers/ratings, no franchise-order logic, no Ukrainian translation yet. Those are separate
slices to build next.

## Setup

1. Get a free Steam Web API key: https://steamcommunity.com/dev/apikey
   (requires a Steam account with a phone number attached).
2. Copy `.env.example` to `.env` and fill in:
   - `STEAM_API_KEY` — from step 1.
   - `SESSION_SECRET_KEY` — generate with:
     `python -c "import secrets; print(secrets.token_hex(32))"`
   - `APP_BASE_URL` — leave as `http://localhost:8000` for local dev.
   - `DATABASE_URL` — leave unset to use a local SQLite file, or see "Running on PostgreSQL" below.
3. Install dependencies:
   ```
   poetry install
   ```
4. Create the database tables:
   ```
   poetry run alembic upgrade head
   ```
5. Run it:
   ```
   poetry run uvicorn app.main:app --reload
   ```
6. Open http://localhost:8000, click "Log in through Steam".

## Running on PostgreSQL

SQLite is enough for development. Production uses PostgreSQL behind PgBouncer, and `docker-compose.yml` starts the same pair locally
(needs Docker; the ports are published on 127.0.0.1 only and the passwords are throwaway):

```
docker compose up -d
docker compose ps        # wait until both say "healthy"
```

Point the app at PgBouncer (port 6432) in `.env`, and run the migrations against PostgreSQL itself (port 5432), because schema changes are administration work, not traffic:

```
DATABASE_URL=postgresql+psycopg://gamepicker:gamepicker@localhost:6432/gamepicker
```
```
$env:DATABASE_URL = "postgresql+psycopg://gamepicker:gamepicker@localhost:5432/gamepicker"
poetry run alembic upgrade head
Remove-Item Env:DATABASE_URL
```

To run the whole test suite on PostgreSQL instead of SQLite (use port 5432, not PgBouncer's; it works in a separate `gamepicker_test` database, never in `gamepicker`):

```
$env:PG_TEST_URL = "postgresql+psycopg://gamepicker:gamepicker@localhost:5432/gamepicker"
poetry run pytest -p tests.pg_shim
Remove-Item Env:PG_TEST_URL
```

The pool sizes (`DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT_SECONDS`) are explained in `.env.example`.

## Known limitations (by design, for this slice)

- **Private/friends-only profiles return zero games.** Steam's
  `GetOwnedGames` endpoint only returns data if the account's "game details"
  privacy setting is Public. There's no API-level way around this.
- **No rate limiting yet** on `/games/refresh` — add this (SlowAPI, already
  in your stack) before this is public-facing, so a user can't hammer the
  Steam API by mashing the button.
- **Games are keyed by Steam appid, not name** — this is deliberate, since
  it's what actually distinguishes a remaster/remake from the original when
  they share a display name.
- **Re-syncing your library preserves your flags.** Running "Fetch my
  games" again never resets `completed` or `included_in_random` on games
  you already have — only newly-purchased games get the defaults.

## Site name

The name shown in the header, titles and footer is the `SITE_NAME` setting (default "Videogames Randomizer"); set it in `.env` to change it.

## Wallpaper generator (developer tool for now)

`app/wallpaper/engine.py`, `covers.py` and `job.py` build a collage background from a list of game covers; it is not connected
to the website yet. Needs Pillow (`poetry add pillow`) and network access to Steam's CDN. Try it on your own library:

    poetry run python -m app.wallpaper.cli --steamid <your SteamID> --size 3840x2160 --out wallpaper.jpg

Details, measurements and open decisions are in `docs/DESIGN.md`.

## Frontend assets

Everything the browser loads from `/static` lives in `app/static/` (the app must be started from the project root, since the path is relative):

- `css/themes.css` - the three color themes (`midnight`, `console`, `neon`) as CSS custom properties.
  Colors and contrast measurements are documented in `docs/DESIGN.md`; change both together.
- `css/app.css`, `css/library.css` - layout and components; they contain no literal colors.
- `js/theme.js` - dark-mode switch (saved in `localStorage`, falls back to the OS light/dark preference).
- `js/konami.js` - easter egg: the Konami code unlocks a secret `neon` theme (see `docs/DESIGN.md`).
- `js/library.js` - the library checklist: search, select/deselect all, tick/untick games, then **Apply** saves all changes in one request.
- `img/` - images you add yourself: `bg.png` (page background), `shuffle.png` (favicon) and Valve's unaltered `sits_01.png` sign-in button.
- `fonts/` - self-hosted Exo 2, Inter and Press Start 2P (latin + cyrillic), SIL OFL 1.1.
  Keep the `OFL-*.txt` files next to the fonts.
- `docs/theme-preview.html` is a standalone page (not served by the app) for trying palettes and fonts in a browser.

When the app sits behind Nginx, `/static/` can be served directly by Nginx from `app/static/`.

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

Before committing, run the whole pre-commit check (tests, type check, migrations apply cleanly and match the models, the app imports):

```
pwsh scripts/check.ps1
```

The type-check step needs pyright in the project environment (`poetry add --group dev pyright`); without it that step is skipped with a warning.

Covers the randomizer, all DB/crud logic (idempotent upserts, flag
preservation on re-sync, included/excluded filtering, batch include/exclude)
the HTTP endpoints for the library checklist against an in-memory
SQLite DB, and the wallpaper renderer/cover downloader (synthetic images and a
mocked HTTP transport, so no network). The browser-side JavaScript has no automated tests yet. The Steam OpenID handshake itself still requires a live Steam
login and browser redirect, so that part needs manual testing locally.