"""Collage background generator.

`engine` renders the image, `covers` downloads cover art, `job` is the single entry point that ties them together,
`storage` says where a person's finished wallpaper lives, and `cli` is a developer tool (`python -m app.wallpaper.cli`).
The web side (make one, switch it on and off, download it) is `app/routers/wallpaper.py`; `delete` is the operator command.
Only `cli` and `delete` touch the database.
Nothing is re-exported here; import the module you need.
"""