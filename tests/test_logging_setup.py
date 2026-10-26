"""Logging to a file as well as the terminal (app/logging_setup.py)."""

import logging
import os
import subprocess
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pytest

import app.main  # noqa: F401  (attaches the access-log redaction filter to the real uvicorn.access logger, as in production)
from app.logging_setup import BACKUP_COUNT, MAX_BYTES, configure_logging
from app.routers.auth import CALLBACK_PATH

LOGGER_NAMES = ("", "uvicorn", "uvicorn.access")


@pytest.fixture(autouse=True)
def _restore_loggers():
    """configure_logging() edits process-wide loggers; put them back exactly as found so no other test sees a file handler."""
    saved = {name: (list(logging.getLogger(name).handlers), logging.getLogger(name).level, logging.getLogger(name).propagate) for name in LOGGER_NAMES}
    yield
    for name, (handlers, level, propagate) in saved.items():
        target = logging.getLogger(name)
        target.propagate = propagate
        for handler in list(target.handlers):
            if handler not in handlers:
                target.removeHandler(handler)
                handler.close()
        target.setLevel(level)


def flush_all():
    for name in LOGGER_NAMES:
        for handler in logging.getLogger(name).handlers:
            handler.flush()


def test_an_app_log_line_reaches_the_file(tmp_path):
    log = tmp_path / "app.log"
    configure_logging(str(log), "INFO")

    logging.getLogger("app.something").info("sync finished for %s", "steam1")
    flush_all()

    line = log.read_text(encoding="utf-8")
    assert "INFO" in line and "app.something: sync finished for steam1" in line


def test_the_level_is_respected(tmp_path):
    log = tmp_path / "app.log"
    configure_logging(str(log), "WARNING")

    logging.getLogger("app.something").info("quiet")
    logging.getLogger("app.something").warning("loud")
    flush_all()

    text = log.read_text(encoding="utf-8")
    assert "loud" in text and "quiet" not in text


def test_uvicorns_own_loggers_are_written_to_the_file_exactly_once(tmp_path):
    """Under uvicorn they do not propagate to the root logger, so each needs the handler itself; a lost line or a duplicate both fail this."""
    for name in ("uvicorn", "uvicorn.access"):
        logging.getLogger(name).propagate = False  # what uvicorn's own logging config sets; pytest never runs that config
    log = tmp_path / "app.log"
    configure_logging(str(log))

    logging.getLogger("uvicorn.error").error("Exception in ASGI application")
    logging.getLogger("uvicorn.access").info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:1", "GET", "/", "1.1", 200)
    flush_all()

    text = log.read_text(encoding="utf-8")
    assert text.count("Exception in ASGI application") == 1
    assert text.count('"GET / HTTP/1.1" 200') == 1


def test_a_propagating_uvicorn_logger_is_not_written_twice(tmp_path):
    """If uvicorn's logging config ever changes so that these propagate, the root handler already covers them."""
    log = tmp_path / "app.log"
    configure_logging(str(log))

    logging.getLogger("uvicorn.error").error("only once please")
    flush_all()

    assert log.read_text(encoding="utf-8").count("only once please") == 1


def test_the_login_assertion_is_redacted_in_the_file_too(tmp_path):
    log = tmp_path / "app.log"
    configure_logging(str(log))

    logging.getLogger("uvicorn.access").info(
        '%s - "%s %s HTTP/%s" %d', "127.0.0.1:1", "GET", f"{CALLBACK_PATH}?openid.sig=SECRET-SIGNATURE", "1.1", 303
    )
    flush_all()

    text = log.read_text(encoding="utf-8")
    assert "SECRET-SIGNATURE" not in text
    assert f"{CALLBACK_PATH}?[redacted]" in text


def test_a_traceback_is_written_with_its_lines(tmp_path):
    log = tmp_path / "app.log"
    configure_logging(str(log))

    try:
        raise ValueError("boom detail")
    except ValueError:
        logging.getLogger("app.something").exception("unplanned")
    flush_all()

    text = log.read_text(encoding="utf-8")
    assert "Traceback (most recent call last)" in text and "ValueError: boom detail" in text


def test_non_ascii_text_is_written_as_utf8(tmp_path):
    """Game names are not ASCII, and the Windows default encoding would raise on them."""
    log = tmp_path / "app.log"
    configure_logging(str(log))

    logging.getLogger("app.something").info("Ведьмак 3: Дикая Охота ™")
    flush_all()

    assert "Ведьмак 3: Дикая Охота ™" in log.read_text(encoding="utf-8")


def test_configuring_twice_does_not_duplicate_lines_and_follows_the_new_path(tmp_path):
    first, second = tmp_path / "one.log", tmp_path / "two.log"
    configure_logging(str(first))
    configure_logging(str(second))

    logging.getLogger("app.something").info("only once")
    flush_all()

    assert second.read_text(encoding="utf-8").count("only once") == 1
    assert not first.exists()  # delay=True and the handler was replaced before any record was written


def test_the_file_rotates_instead_of_growing_forever(tmp_path):
    configure_logging(str(tmp_path / "app.log"))

    handlers = [h for h in logging.getLogger().handlers if isinstance(h, RotatingFileHandler)]
    assert len(handlers) == 1
    assert handlers[0].maxBytes == MAX_BYTES == 5 * 1024 * 1024
    assert handlers[0].backupCount == BACKUP_COUNT == 5


def test_the_file_is_opened_as_utf8_whatever_the_platform_default_is(tmp_path, monkeypatch):
    """The constructor call is recorded because the platform default (UTF-8 on Linux and in Python's UTF-8 mode) would hide a missing argument.
    On Windows the default is cp1252, which raises on a game name like the one in the test above."""
    import app.logging_setup as module

    seen = {}

    class Recording(RotatingFileHandler):
        def __init__(self, *args, **kwargs):
            seen.update(kwargs)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(module, "RotatingFileHandler", Recording)
    configure_logging(str(tmp_path / "app.log"))

    assert seen["encoding"] == "utf-8"


def test_the_folder_is_created(tmp_path):
    log = tmp_path / "does" / "not" / "exist" / "app.log"
    configure_logging(str(log))

    logging.getLogger("app.something").info("hello")
    flush_all()

    assert log.exists()


def test_an_empty_path_means_no_file():
    configure_logging("")

    for name in LOGGER_NAMES:
        assert not any(isinstance(h, RotatingFileHandler) for h in logging.getLogger(name).handlers)


def test_a_file_that_cannot_be_used_does_not_stop_the_app(tmp_path, caplog):
    """The folder cannot be created because a regular file is in the way."""
    (tmp_path / "blocker").write_text("not a folder")

    with caplog.at_level(logging.WARNING):
        configure_logging(str(tmp_path / "blocker" / "app.log"))

    assert "Logging to the file" in caplog.text and "disabled" in caplog.text
    for name in LOGGER_NAMES:
        assert not any(isinstance(h, RotatingFileHandler) for h in logging.getLogger(name).handlers)


def test_the_default_setting_points_into_the_ignored_logs_folder():
    """A log path that git does not ignore would put log lines (and one day, something sensitive) into a commit."""
    from app.config import Settings

    default = Settings.model_fields["log_file"].default
    assert default == "logs/app.log"
    gitignore = (Path(__file__).resolve().parent.parent / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "logs/" in gitignore


def test_importing_the_app_sets_up_the_log_file_from_the_settings(tmp_path):
    """The wiring in app/main.py, checked in a fresh process because it happens once, at import time."""
    log = tmp_path / "wired" / "app.log"
    code = "import logging, app.main; logging.getLogger('app.check').warning('wired-ok')"
    env = {**os.environ, "LOG_FILE": str(log), "LOG_LEVEL": "INFO", "PYTHONDONTWRITEBYTECODE": "1"}

    subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parent.parent, env=env, check=True, capture_output=True)

    assert "app.check: wired-ok" in log.read_text(encoding="utf-8")