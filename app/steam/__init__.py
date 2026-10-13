"""Everything that talks to Steam: `client` (Web API: owned games, display name, the two error types) and `auth` (OpenID sign-in).

Nothing in this package imports the database layer or the routers, so it can be tested with Steam stubbed out.
Nothing is re-exported here; import the module you need (`from app.steam.client import get_owned_games`).
"""