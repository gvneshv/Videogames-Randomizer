"""Tests for the wallpaper renderer (app/wallpaper/engine.py).
Uses small synthetic covers;
no network."""

import random

import pytest
from PIL import Image, ImageChops, ImageStat

from app.wallpaper import engine as wallpaper


def make_cover(color, size=(200, 300)):
    return Image.new("RGB", size, color)


def rgb_at(image, xy):
    """An RGB pixel as a tuple.
    (Pillow's type stubs say getpixel() may return a number or None; this narrows it for type checkers.)"""
    value = image.getpixel(xy)
    assert isinstance(value, tuple)
    return value


def gray_at(image, xy):
    """A single-channel (mode "L") pixel as an int, for the same reason as rgb_at."""
    value = image.getpixel(xy)
    assert isinstance(value, int)
    return value


def red_range(image):
    """(min, max) of the red channel.
    Via ImageStat because Image.getextrema() has a union return type that type checkers can't index."""
    low, high = ImageStat.Stat(image).extrema[0]
    return low, high


def gradient(width, height):
    """A smooth image, so a geometry mistake shows up as a large pixel difference instead of hiding in noise."""
    image = Image.new("RGB", (width, height))
    image.putdata([(x * 255 // width, y * 255 // height, (x + y) * 255 // (width + height)) for y in range(height) for x in range(width)])
    return image


@pytest.mark.parametrize(
    "requested, expected",
    [
        ((3840, 2160), (3840, 2160)),  # already at the limit
        ((1920, 1080), (1920, 1080)),  # normal screen untouched
        ((5120, 1440), (3840, 1080)),  # ultrawide: scaled to fit, same shape
        ((7680, 4320), (3840, 2160)),  # 8K: scaled down
        ((100000, 100000), (2160, 2160)),  # absurd values are clipped, then fit
    ],
)
def test_clamp_size_bounds_untrusted_input_and_keeps_the_aspect_ratio(requested, expected):
    assert wallpaper.clamp_size(*requested) == expected


def test_clamp_size_upscales_tiny_screens_and_survives_nonsense():
    width, height = wallpaper.clamp_size(390, 844)  # a phone
    assert width * height >= wallpaper.MIN_AREA * 0.99
    assert abs(width / height - 390 / 844) < 0.01
    width, height = wallpaper.clamp_size(0, -5)  # negative/zero must not crash or return zero
    assert width > 0 and height > 0


def test_rotated_crop_matches_pillow_rotate_then_center_crop():
    source = gradient(500, 450)
    out = (200, 120)
    for angle in (-50.0, 20.0, 90.0):
        big = source.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=wallpaper.BACKGROUND)
        left, top = (big.width - out[0]) // 2, (big.height - out[1]) // 2
        expected = big.crop((left, top, left + out[0], top + out[1]))
        actual = wallpaper._rotated_crop(source, out, angle)
        assert red_range(ImageChops.difference(expected, actual))[1] <= 2

    # Guard against a vacuous test: the wrong direction must be clearly different.
    wrong = wallpaper._rotated_crop(source, out, 50.0)
    big = source.rotate(-50.0, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=wallpaper.BACKGROUND)
    left, top = (big.width - out[0]) // 2, (big.height - out[1]) // 2
    assert red_range(ImageChops.difference(big.crop((left, top, left + out[0], top + out[1])), wrong))[1] > 20


def test_collage_has_no_gaps_and_the_rotated_window_never_samples_outside_it(monkeypatch):
    # With the gap between covers switched off, covers of one identical size must leave NO pixel of the collage as background (the gap itself has its own test below);
    monkeypatch.setattr(wallpaper, "GAP", 0)
    # Then NO pixel of the collage may be background, and a window sampled from it must be uniformly bright:
    # a dark pixel would mean either a gap along an edge (rows must overhang the right edge) or that the source canvas was too small and the window reached outside it.
    rng = random.Random(1)
    covers = [make_cover((250, 250, 250)) for _ in range(5)]
    for size in ((640, 360), (1920, 1080), (360, 780)):  # landscape, normal, portrait
        collage = wallpaper._build_collage(covers, wallpaper._source_size(*size, wallpaper.ROTATION_DEGREES), rng)
        assert red_range(collage)[0] == 250, f"gap in the collage for {size}"
        window = wallpaper._rotated_crop(collage, size, wallpaper.ROTATION_DEGREES)
        assert red_range(window)[0] == 250, f"window sampled outside the collage for {size}"


def test_covers_sit_exactly_the_gap_apart_and_the_gap_is_thin():
    rng = random.Random(1)
    cover = make_cover((250, 250, 250))
    prepared = wallpaper._prepare([cover])
    assert prepared[0].height == wallpaper.COVER_HEIGHT  # one height for every cover, so no ragged bottoms

    canvas = wallpaper._build_collage(prepared, (wallpaper.COVER_HEIGHT * 4, wallpaper.COVER_HEIGHT * 3), rng)
    width = prepared[0].width
    inside = rgb_at(canvas, (width // 2, wallpaper.COVER_HEIGHT // 2))
    between = rgb_at(canvas, (width + wallpaper.GAP // 2, wallpaper.COVER_HEIGHT // 2))
    next_cover = rgb_at(canvas, (width + wallpaper.GAP + 2, wallpaper.COVER_HEIGHT // 2))
    assert inside[0] == 250 and next_cover[0] == 250 and between == wallpaper.BACKGROUND
    assert 1 <= wallpaper.GAP <= 5  # "2-5 px" was the brief; the exact value is a taste

    dark = sum(canvas.crop((0, 0, wallpaper.COVER_HEIGHT * 3, wallpaper.COVER_HEIGHT * 2)).convert("L").histogram()[:100])
    assert dark / (wallpaper.COVER_HEIGHT * 3 * wallpaper.COVER_HEIGHT * 2) < 0.05


def test_render_returns_the_clamped_size_as_rgb():
    image = wallpaper.render_wallpaper([make_cover((200, 50, 50))], 1920, 1080, seed=1)
    assert image.size == (1920, 1080) and image.mode == "RGB"
    assert wallpaper.render_wallpaper([make_cover((9, 9, 9))], 7680, 4320, seed=1).size == (3840, 2160)


def test_render_is_deterministic_for_a_seed_and_differs_between_seeds():
    covers = [make_cover((40 * i, 255 - 40 * i, 90)) for i in range(6)]
    a = wallpaper.render_wallpaper(covers, 1280, 720, seed=7)
    b = wallpaper.render_wallpaper(covers, 1280, 720, seed=7)
    c = wallpaper.render_wallpaper(covers, 1280, 720, seed=8)
    assert ImageChops.difference(a, b).getbbox() is None
    assert ImageChops.difference(a, c).getbbox() is not None


def test_corners_are_darkened_and_the_center_is_untouched():
    image = wallpaper.render_wallpaper([make_cover((240, 240, 240))], 1280, 720, seed=3)
    center = rgb_at(image, (640, 360))
    corner = rgb_at(image, (2, 2))
    assert min(center) > 200  # the middle keeps the covers' brightness
    assert max(corner) < 60  # the very corner is nearly black (strength 0.90)
    for x, y in ((1277, 2), (2, 717), (1277, 717)):  # and so are the other three corners
        assert max(rgb_at(image, (x, y))) < 60


def test_corner_mask_is_unity_outside_the_zones_and_smooth_inside():
    mask = wallpaper._corner_mask((800, 450))
    assert gray_at(mask, (400, 225)) == 255
    values = [gray_at(mask, (x, 0)) for x in range(0, 400, 10)]  # walking from the top-left corner towards the middle
    assert values == sorted(values)  # never gets darker moving away from the corner


def test_render_needs_at_least_one_cover_and_works_with_just_one():
    with pytest.raises(ValueError):
        wallpaper.render_wallpaper([], 1280, 720, seed=1)
    assert wallpaper.render_wallpaper([make_cover((10, 200, 10), size=(60, 90))], 1280, 720, seed=1).size == (1280, 720)


def test_slots_needed_is_bounded_and_grows_with_size():
    assert 1 <= wallpaper.slots_needed(1280, 720) <= wallpaper.slots_needed(3840, 2160) <= wallpaper.MAX_UNIQUE_COVERS


def test_encode_jpeg_produces_a_jpeg():
    data = wallpaper.encode_jpeg(Image.new("RGB", (64, 64), (1, 2, 3)))
    assert data[:3] == b"\xff\xd8\xff"

# ---- storage -------------------------------------------------------------------------------------------------------------------------


def test_saving_replaces_the_old_file_atomically_and_leaves_no_partial_file(tmp_path):
    from app.wallpaper.storage import save_wallpaper, wallpaper_path, wallpaper_version

    assert wallpaper_version("1", tmp_path) is None
    save_wallpaper("1", b"one", tmp_path)
    save_wallpaper("1", b"two", tmp_path)

    assert wallpaper_path("1", tmp_path).read_bytes() == b"two" and wallpaper_version("1", tmp_path) is not None
    assert [p.name for p in wallpaper_path("1", tmp_path).parent.iterdir()] == ["1.jpg"]


def test_a_failed_write_keeps_the_old_file_and_cleans_up(tmp_path, monkeypatch):
    import os

    from app.wallpaper.storage import save_wallpaper, wallpaper_path

    save_wallpaper("1", b"old", tmp_path)

    def broken(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", broken)
    with pytest.raises(OSError):
        save_wallpaper("1", b"new", tmp_path)

    assert wallpaper_path("1", tmp_path).read_bytes() == b"old"
    assert [p.name for p in wallpaper_path("1", tmp_path).parent.iterdir()] == ["1.jpg"]


@pytest.mark.parametrize("bad", ["../x", "1/2", "", "abc", "１２"])
def test_a_steamid_that_is_not_digits_never_becomes_a_path(bad, tmp_path):
    from app.wallpaper.storage import wallpaper_path

    with pytest.raises(ValueError):
        wallpaper_path(bad, tmp_path)


def test_nobody_waits_who_has_no_wallpaper_and_the_wait_counts_down_from_the_file_time(tmp_path):
    import datetime
    import time

    from app.wallpaper.storage import COOLDOWN, cooldown_remaining, save_wallpaper, wallpaper_path

    assert cooldown_remaining("1", tmp_path) == datetime.timedelta(0)

    save_wallpaper("1", b"x", tmp_path)
    made = wallpaper_path("1", tmp_path).stat().st_mtime_ns
    hour = 3600 * 10**9
    assert abs(cooldown_remaining("1", tmp_path, now_ns=made) - COOLDOWN) < datetime.timedelta(seconds=1)
    assert abs(cooldown_remaining("1", tmp_path, now_ns=made + 5 * hour) - datetime.timedelta(hours=19)) < datetime.timedelta(seconds=1)
    assert cooldown_remaining("1", tmp_path, now_ns=made + 25 * hour) == datetime.timedelta(0)
    assert cooldown_remaining("1", tmp_path, now_ns=time.time_ns()) > datetime.timedelta(hours=23)
