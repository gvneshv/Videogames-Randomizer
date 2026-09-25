# Game Picker (MVP slice 1)

Log in with Steam, fetch your owned games, get one picked at random.

## What this does NOT do yet

This is intentionally the smallest possible working slice. No database, no
accounts beyond the Steam session itself, no cover art/trailers/ratings, no
checked/unchecked game list, no franchise-order logic. Those are separate
slices to build next.

## Setup

1. Get a free Steam Web API key: https://steamcommunity.com/dev/apikey
   (requires a Steam account with a phone number attached).
2. Copy `.env.example` to `.env` and fill in:
   - `STEAM_API_KEY` — from step 1.
   - `SESSION_SECRET_KEY` — generate with:
     `python -c "import secrets; print(secrets.token_hex(32))"`
   - `APP_BASE_URL` — leave as `http://localhost:8000` for local dev.
3. Install dependencies:
   ```
   poetry install
   ```
4. Run it:
   ```
   poetry run uvicorn app.main:app --reload
   ```
5. Open http://localhost:8000, click "Log in through Steam".

## Known limitations (by design, for this slice)

- **Game list is not persisted.** It's cached in server memory per SteamID
  and is lost on restart. A real DB arrives in the next slice.
- **Single-process only.** The in-memory cache won't work if you run
  multiple worker processes — fine for local dev, not for production.
- **Private/friends-only profiles return zero games.** Steam's
  `GetOwnedGames` endpoint only returns data if the account's "game details"
  privacy setting is Public. There's no API-level way around this.
- **No rate limiting yet** on `/games/refresh` — add this (SlowAPI) before this is public-facing, so a user can't hammer the
  Steam API by mashing the button.

## Testing

```
poetry run pytest
```

Only the randomizer has automated tests right now — the Steam OpenID
handshake genuinely requires a live Steam login and browser redirect, so
it needs manual testing locally.
