"""Collage wallpaper rendering: the pure image logic, with no network, database or global state.

Derived from the standalone make_wallpaper.py.
What changed for the app, and why:

- The look is FIXED (module constants below), not user-configurable: rows of covers, the whole collage tilted, corners darkened.
  The original's other modes (vertical layout, large/mixed covers, per-cover darkening, soften, gap)
  were never used by the app's look and were removed rather than carried as dead options.
- No numpy.
  The corner-darkening mask is smooth, so it is computed on a small grid and scaled up, which is both cheaper and one dependency lighter (Pillow only).
- Much less memory.
  The original built an oversized canvas, rotated it with expand=True (a ~63-megapixel image at 4K) and then cropped the middle.
  Here the output pixels are sampled straight from the unrotated collage with one affine transform,
  so the rotated canvas never exists and the source canvas has no extra margin (see _source_size).
- Every cover is scaled to ONE height and neighbours are separated by a thin GAP.
  The original varied each cover's size by +/-5%, which left uneven dark slivers under the shorter ones; the owner wanted the covers close together.
- The random seed is a parameter, so each user (and each regeneration) can get a different layout.
- The screen size comes from the browser and is untrusted, so clamp_size() bounds it before anything is allocated.

All functions here are synchronous and CPU-bound;
callers in async code should run render_wallpaper() in a worker thread.
"""

from __future__ import annotations

import io
import math
import random
from collections.abc import Sequence

from PIL import Image, ImageChops

# ---- The look (not user-facing) ----------------------------------------------------------------------------------------------------

COVER_HEIGHT = 300  # px, in the unrotated collage; every cover is scaled to exactly this height, so a row has no ragged bottom edge
GAP = 3  # px of background between neighbouring covers (and rows), in the unrotated collage, which is about 1:1 with the output pixels at 4K. 0 = touching
ROTATION_DEGREES = -50.0  # of the whole collage; negative = clockwise (same convention as Pillow's Image.rotate)
BACKGROUND = (10, 10, 12)  # shows through only if covers don't fill the canvas (they always should)
CORNER_RADIUS = 0.45  # size of each darkened corner zone, as a fraction of the image width/height
CORNER_STRENGTH = 0.90  # 0 = no darkening, 1 = black at the very corner
JPEG_QUALITY = 88

# ---- Safety limits -----------------------------------------------------------------------------------------------------------------

MAX_SIZE = (3840, 2160)  # rendering at this size peaks around 0.2 GB of RAM; memory grows with the square of the size
MIN_AREA = 1280 * 720  # tiny screens (phones) still get a reasonably sharp image, which the browser then scales down
MAX_UNIQUE_COVERS = 150  # more variety than this isn't visible at wallpaper scale and just costs downloads
_EDGE_PAD = 4  # extra source pixels around the sampled area so bicubic resampling never reads outside the canvas
_MASK_DOWNSCALE = 8  # the darkening mask is computed at 1/8 size and scaled up (it is a smooth gradient)


def clamp_size(width: int, height: int) -> tuple[int, int]:
    """Bound an untrusted requested size, keeping its aspect ratio.

    Too big is scaled down to fit MAX_SIZE;
    too small is scaled up to about MIN_AREA pixels;
    absurd values are clipped first.
    Example: a 5120x1440 ultrawide becomes 3840x1080 (same shape, fits the limit).
    """
    width = min(max(int(width), 320), 16384)
    height = min(max(int(height), 320), 16384)
    scale = max(1.0, math.sqrt(MIN_AREA / (width * height)))
    scale = min(scale, MAX_SIZE[0] / width, MAX_SIZE[1] / height)
    return round(width * scale), round(height * scale)


def _source_size(width: int, height: int, angle_degrees: float) -> tuple[int, int]:
    """Size of the unrotated collage needed so a rotated width x height window fits entirely inside it.

    That is the bounding box of the output rectangle rotated back by the angle, plus a few pixels of padding.
    """
    angle = math.radians(angle_degrees)
    cos_a, sin_a = abs(math.cos(angle)), abs(math.sin(angle))
    return (
        math.ceil(width * cos_a + height * sin_a) + 2 * _EDGE_PAD,
        math.ceil(width * sin_a + height * cos_a) + 2 * _EDGE_PAD,
    )


def slots_needed(width: int, height: int) -> int:
    """How many unique covers are worth fetching for this output size (capped at MAX_UNIQUE_COVERS).

    Roughly the number of covers that fit on the source canvas.
    If the user owns fewer, the layout simply repeats them.
    """
    source_w, source_h = _source_size(width, height, ROTATION_DEGREES)
    cover_area = COVER_HEIGHT * (COVER_HEIGHT * 2 / 3)  # Steam library covers are 2:3 portraits
    return min(MAX_UNIQUE_COVERS, math.ceil(source_w * source_h / cover_area))


def _prepare(covers: Sequence[Image.Image]) -> list[Image.Image]:
    """Resize every cover to COVER_HEIGHT, keeping its proportions."""
    prepared = []
    for cover in covers:
        width = max(1, round(cover.width * COVER_HEIGHT / cover.height))
        prepared.append(cover.convert("RGB").resize((width, COVER_HEIGHT), Image.Resampling.LANCZOS))
    return prepared


def _build_collage(covers: list[Image.Image], size: tuple[int, int], rng: random.Random) -> Image.Image:
    """Lay covers out left-to-right in rows, repeating (reshuffled) when they run out, GAP pixels apart.

    A row is complete once it reaches the right edge, so its last cover overhangs the canvas (paste() clips it), just as the last row overhangs the bottom.
    Wrapping BEFORE a cover that doesn't fit would leave a background-colored strip along the right edge,
    and now that the source canvas has no extra margin the rotated output window can reach it.
    """
    canvas_w, canvas_h = size
    canvas = Image.new("RGB", size, BACKGROUND)
    order = list(covers)
    index = x = y = row_height = 0

    while y < canvas_h:
        if index >= len(order):
            rng.shuffle(order)  # a new pass over the same covers, in a different order
            index = 0
        cover = order[index]
        canvas.paste(cover, (x, y))
        x += cover.width + GAP
        row_height = max(row_height, cover.height)
        index += 1
        if x >= canvas_w:  # row is full: next row
            x, y, row_height = 0, y + row_height + GAP, 0
    return canvas


def _rotated_crop(source: Image.Image, size: tuple[int, int], angle_degrees: float) -> Image.Image:
    """Rotate `source` by the angle about its center and return the central `size` window, without building the rotated image.

    Pillow's transform() fills each OUTPUT pixel (x, y) from the INPUT position (a*x + b*y + c, d*x + e*y + f).
    For a rotation the input position is the output offset from the window's center, rotated back by the angle, around the source's center.
    This matches img.rotate(angle, expand=True) followed by a center crop (checked by a test), up to sub-pixel resampling.
    """
    out_w, out_h = size
    angle = math.radians(angle_degrees)
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    center_x, center_y = source.width / 2, source.height / 2
    coefficients = (
        cos_a, -sin_a, center_x - cos_a * out_w / 2 + sin_a * out_h / 2,
        sin_a, cos_a, center_y - sin_a * out_w / 2 - cos_a * out_h / 2,
    )
    return source.transform(size, Image.Transform.AFFINE, coefficients, resample=Image.Resampling.BICUBIC, fillcolor=BACKGROUND)


def _corner_mask(size: tuple[int, int]) -> Image.Image:
    """Brightness multiplier per pixel (mode "L", 255 = unchanged) that darkens the four corners with a smooth falloff.

    For each pixel: distance to its nearest corner, measured in units of CORNER_RADIUS x the image size, turned into a smoothstep.
    Computed on a grid 1/_MASK_DOWNSCALE the size and scaled up bilinearly: the mask is a smooth gradient, so nothing is lost.
    """
    width, height = size
    mask_w, mask_h = max(2, math.ceil(width / _MASK_DOWNSCALE)), max(2, math.ceil(height / _MASK_DOWNSCALE))
    data = bytearray(mask_w * mask_h)
    for j in range(mask_h):
        v = (j + 0.5) / mask_h
        dv = min(v, 1 - v) / CORNER_RADIUS
        for i in range(mask_w):
            u = (i + 0.5) / mask_w
            distance = math.hypot(min(u, 1 - u) / CORNER_RADIUS, dv)
            falloff = max(0.0, min(1.0, 1.0 - distance))
            falloff = falloff * falloff * (3.0 - 2.0 * falloff)
            data[j * mask_w + i] = round(255 * (1.0 - CORNER_STRENGTH * falloff))
    return Image.frombytes("L", (mask_w, mask_h), bytes(data)).resize(size, Image.Resampling.BILINEAR)


def _darken_corners(image: Image.Image) -> Image.Image:
    mask = _corner_mask(image.size)
    return ImageChops.multiply(image, Image.merge("RGB", (mask, mask, mask)))


def render_wallpaper(covers: Sequence[Image.Image], width: int, height: int, seed: int) -> Image.Image:
    """Render the wallpaper from already-decoded covers.
    The returned image has the CLAMPED size (see clamp_size).

    Deterministic for a given (covers, size, seed).
    Raises ValueError if there are no covers.
    """
    if not covers:
        raise ValueError("at least one cover is required")
    size = clamp_size(width, height)
    rng = random.Random(seed)

    shuffled = list(covers)
    rng.shuffle(shuffled)
    collage = _build_collage(_prepare(shuffled), _source_size(*size, ROTATION_DEGREES), rng)
    return _darken_corners(_rotated_crop(collage, size, ROTATION_DEGREES))


def encode_jpeg(image: Image.Image) -> bytes:
    """JPEG bytes for the background.
    (The original saved a PNG, where `quality` is ignored and files are several times larger.)"""
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)
    return buffer.getvalue()