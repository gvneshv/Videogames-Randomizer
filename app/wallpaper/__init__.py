"""Collage background generator.
Not wired into the site yet (slice D).

`engine` renders the image, `covers` downloads cover art, `job` is the single entry point that ties them together,
and `cli` is a developer tool (`python -m app.wallpaper.cli`).
Only `cli` touches the database.
Nothing is re-exported here; import the module you need.
"""