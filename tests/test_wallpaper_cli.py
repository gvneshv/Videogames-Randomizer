"""The developer CLI (app/wallpaper/cli.py): argument handling and the happy path, with the network job stubbed out."""

import argparse
import sys

import pytest

from app.wallpaper import cli as wallpaper_cli


def test_parse_size():
    assert wallpaper_cli._parse_size("3840x2160") == (3840, 2160)
    assert wallpaper_cli._parse_size("1280X720") == (1280, 720)
    with pytest.raises(argparse.ArgumentTypeError):
        wallpaper_cli._parse_size("big")


def test_cli_writes_the_file_and_passes_the_arguments_through(monkeypatch, tmp_path, capsys):
    calls = []

    async def fake_build(appids, width, height, seed):
        calls.append((list(appids), width, height, seed))
        return b"\xff\xd8\xff-fake-jpeg"

    monkeypatch.setattr(wallpaper_cli, "build_wallpaper", fake_build)
    out = tmp_path / "w.jpg"
    monkeypatch.setattr(sys, "argv", ["wallpaper_cli", "--appids", "10, 20,30", "--size", "1600x900", "--seed", "7", "--out", str(out)])

    assert wallpaper_cli.main() == 0

    assert calls == [([10, 20, 30], 1600, 900, 7)]
    assert out.read_bytes().startswith(b"\xff\xd8\xff")
    assert "seed 7" in capsys.readouterr().out