"""Where the application's log lines go: the terminal, and a rotating file you can search later.

Called once from `app/main.py` at import time.
It must run AFTER uvicorn has configured its own loggers, which it has by the time it imports the app (`uvicorn app.main:app`).

Why three loggers get the file handler and not just the root one:
uvicorn's `uvicorn` and `uvicorn.access` loggers have `propagate = False` and their own console handler, so records on them never reach the root logger.
(`uvicorn.error` propagates to `uvicorn`, so it is covered by that one.)
Attaching the file handler to each of the three therefore writes every line exactly once.

Secrets: the redaction filters (`app/log/filters.py`) sit on the LOGGERS, and a logger's filters run before any handler sees the record.
So the file gets the same redacted lines as the console, without this module knowing about them.

Rotation is per process.
With more than one worker process writing to the same file, a rollover in one process can interleave with writes from the others (and on Windows the rename can fail).
Run one process per log file, or have the container runtime collect the console output instead (docs/ARCHITECTURE.md, section 10).
"""

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

# 5 MB x (1 current + 5 old) = at most ~30 MB on disk: weeks of history for a small site, and never a full disk.
MAX_BYTES = 5 * 1024 * 1024
BACKUP_COUNT = 5

FORMAT = "%(asctime)s %(levelname)-8s %(name)s: %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

# Handlers carry this name so that calling `configure_logging` twice (a reload, a test) never stacks duplicates.
_FILE_HANDLER_NAME = "app-log-file"
_CONSOLE_HANDLER_NAME = "app-log-console"

# See the module docstring: the root logger plus the two uvicorn loggers that do not propagate to it.
_FILE_LOGGERS = ("", "uvicorn", "uvicorn.access")


def configure_logging(log_file: str, level: str = "INFO") -> None:
    """Send the root logger's records to the console, and every record (uvicorn's included) to `log_file`.

    `log_file` empty means "no file", which is what the test suite uses.
    If the file cannot be opened (a read-only disk, a wrong path, no permission) the app still starts, with a loud warning on the console:
    a site that is up and logging only to the terminal beats one that refuses to start over its log.
    Records below `level` are dropped on the root logger only; uvicorn keeps its own levels.
    """
    formatter = logging.Formatter(FORMAT, DATE_FORMAT)
    root = logging.getLogger()
    root.setLevel(level.upper())

    # Under uvicorn the root logger has no handler (only `uvicorn*` have), so app loggers such as `app.main` would print nothing below WARNING.
    # Skip this when something else (pytest, another server's setup) already installed handlers there, which would print every line twice.
    if not root.handlers:
        console = logging.StreamHandler(sys.stderr)
        console.set_name(_CONSOLE_HANDLER_NAME)
        console.setFormatter(formatter)
        root.addHandler(console)

    if not log_file:
        return

    try:
        path = Path(log_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        # `delay=True`: the file is opened on the first record, so importing the app never creates an empty log by itself.
        # UTF-8 because game names are not ASCII and the Windows default (cp1252) would raise on them.
        handler = RotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8", delay=True)
    except OSError as exc:
        logging.getLogger(__name__).warning("Logging to the file %r is disabled, the file cannot be used: %s", log_file, exc)
        return
    handler.set_name(_FILE_HANDLER_NAME)
    handler.setFormatter(formatter)

    for name in _FILE_LOGGERS:
        target = logging.getLogger(name)
        for old in [h for h in target.handlers if h.get_name() == _FILE_HANDLER_NAME]:
            target.removeHandler(old)  # a previous call's handler, possibly for another path
            old.close()
        # A logger that DOES propagate already reaches the root logger's handler; adding one here would write each line twice.
        # uvicorn's two do not propagate (see the module docstring), so in production all three get the handler.
        if name == "" or not target.propagate:
            target.addHandler(handler)
