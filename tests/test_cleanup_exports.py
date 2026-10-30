"""`python -m app.account.cleanup_exports`: old copies of people's data go, everything else stays."""

import os
import time

import pytest

from app.account import cleanup_exports, data_export
from app.config import settings

DAY = 24 * 60 * 60
A, B = "76561198000000001", "76561198000000002"


@pytest.fixture
def folder(tmp_path, monkeypatch):
    path = tmp_path / "exports"
    path.mkdir()
    monkeypatch.setattr(settings, "export_dir", str(path))
    monkeypatch.setattr(settings, "export_retention_days", 7)
    return path


def _make(folder, name, age_days):
    path = folder / name
    path.write_bytes(b"x")
    stamp = time.time() - age_days * DAY
    os.utime(path, (stamp, stamp))
    return path


def test_copies_older_than_the_retention_are_deleted_and_newer_ones_stay(folder, capsys):
    old, fresh = _make(folder, f"{A}.zip", 8), _make(folder, f"{B}.zip", 6)

    assert cleanup_exports.main([]) == 0

    assert not old.exists() and fresh.exists()
    assert "1 copy deleted" in capsys.readouterr().out


def test_the_days_option_overrides_the_setting(folder):
    path = _make(folder, f"{A}.zip", 2)
    cleanup_exports.main(["--days", "1"])
    assert not path.exists()


def test_a_dry_run_deletes_nothing(folder, capsys):
    path = _make(folder, f"{A}.zip", 30)
    assert cleanup_exports.main(["--dry-run"]) == 0
    assert path.exists() and f"Would delete {A}.zip" in capsys.readouterr().out


def test_leftover_temporary_files_of_a_crashed_export_go_too(folder):
    path = _make(folder, f".{A}.zip.tmp", 9)
    cleanup_exports.main([])
    assert not path.exists()


@pytest.mark.parametrize("name", ["notes.txt", "backup.zip", "7656119800000000.zip", "765611980000000012.zip", f"{A}.zip.bak", f"x{A}.zip", f"{A}.ZIP"])
def test_only_files_named_like_our_copies_are_ever_touched(folder, name):
    path = _make(folder, name, 400)
    cleanup_exports.main([])
    assert path.exists(), f"{name} must not be deleted"


def test_sub_folders_and_what_is_inside_them_are_left_alone(folder):
    inner = folder / f"{A}.zip"
    inner.mkdir()
    keep = _make(inner, f"{B}.zip", 400)
    cleanup_exports.main([])
    assert inner.is_dir() and keep.exists()


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_a_symlink_is_never_followed(folder, tmp_path):
    target = tmp_path / "precious.txt"
    target.write_text("keep me")
    link = folder / f"{A}.zip"
    link.symlink_to(target)
    stamp = time.time() - 400 * DAY
    os.utime(target, (stamp, stamp))
    cleanup_exports.main([])
    assert target.exists() and link.is_symlink()


def test_a_missing_folder_is_not_an_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(settings, "export_dir", str(tmp_path / "never-created"))
    assert cleanup_exports.main([]) == 0
    assert "nothing to clean" in capsys.readouterr().out


def test_a_file_that_cannot_be_deleted_is_reported_and_the_rest_still_go(folder, monkeypatch, capsys):
    stuck, other = _make(folder, f"{A}.zip", 9), _make(folder, f"{B}.zip", 9)
    real_unlink = type(stuck).unlink

    def flaky(self, *args, **kwargs):
        if self.name == stuck.name:
            raise PermissionError("in use")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(type(stuck), "unlink", flaky)

    assert cleanup_exports.main([]) == 2

    assert stuck.exists() and not other.exists()
    assert "Could not delete" in capsys.readouterr().err


def test_a_negative_age_is_refused(folder):
    with pytest.raises(SystemExit):
        cleanup_exports.main(["--days", "-1"])


def test_the_name_helper_refuses_anything_but_a_steamid():
    assert data_export.export_filename(A) == f"{A}.zip"
    for bad in ("../x", "abc", "1234", A + "0", ""):
        with pytest.raises(ValueError):
            data_export.export_filename(bad)
