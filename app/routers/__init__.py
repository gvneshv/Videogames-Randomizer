"""HTTP layer: one module per area (`pages`, `auth`, `library`); `common` holds what several routers share.

Routers read the request, call into `app.db` and `app.steam`, and render a template or redirect.
They never import each other; anything two of them need goes in `common`.
Nothing is re-exported here, so import the module you need (`from app.routers import library`).
"""