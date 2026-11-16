"""Tests for cover downloading (app/wallpaper/covers.py) and the end-to-end job.
The network is replaced by httpx.MockTransport."""

import asyncio
import io

import httpx
import pytest
from PIL import Image

from app.wallpaper import covers, job as wallpaper_job


def jpeg_bytes(size=(600, 900), color=(120, 30, 30)):
    # Noise-free images compress to a few KB, below MIN_COVER_BYTES, so add a pattern to make a realistically sized file.
    image = Image.new("RGB", size, color)
    for i in range(0, size[0], 7):
        image.paste((i % 255, (i * 3) % 255, (i * 5) % 255), (i, 0, i + 3, size[1]))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=95)
    assert len(buffer.getvalue()) >= covers.MIN_COVER_BYTES
    return buffer.getvalue()


def mock_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def run(coro):
    return asyncio.run(coro)


def test_pick_appids_samples_deterministically_and_caps_the_count():
    appids = list(range(1000))
    first = covers.pick_appids(appids, 50, seed=1)
    assert first == covers.pick_appids(list(reversed(appids)), 50, seed=1)  # input order doesn't matter
    assert len(set(first)) == 50
    assert first != covers.pick_appids(appids, 50, seed=2)
    assert sorted(covers.pick_appids([5, 5, 7], 10, seed=1)) == [5, 7]  # duplicates collapse, count is capped by what exists


def test_fetch_covers_downloads_and_shrinks_and_skips_games_without_art():
    def handler(request):
        if "/apps/10/" in str(request.url):
            return httpx.Response(200, content=jpeg_bytes())
        return httpx.Response(404)

    async def go():
        async with mock_client(handler) as client:
            return await covers.fetch_covers([10, 20, 30], target_height=315, client=client)

    images = run(go())
    assert len(images) == 1  # 20 and 30 have no art
    assert images[0].height == 315 and images[0].mode == "RGB"  # shrunk to the collage's size, never kept at 900


def test_fetch_covers_falls_back_to_the_second_filename():
    def handler(request):
        if str(request.url).endswith("library_600x900_2x.jpg"):
            return httpx.Response(200, content=jpeg_bytes(size=(1200, 1800)))
        return httpx.Response(404)

    async def go():
        async with mock_client(handler) as client:
            return await covers.fetch_covers([10], target_height=315, client=client)

    assert len(run(go())) == 1


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, content=b"tiny"),  # placeholder-sized body
        httpx.Response(200, content=b"x" * 5000),  # big enough but not an image
        httpx.Response(500),
    ],
)
def test_fetch_covers_ignores_unusable_responses(response):
    async def go():
        async with mock_client(lambda request: response) as client:
            return await covers.fetch_covers([10], target_height=315, client=client)

    assert run(go()) == []


def test_fetch_covers_survives_network_errors():
    def handler(request):
        raise httpx.ConnectError("no network")

    async def go():
        async with mock_client(handler) as client:
            return await covers.fetch_covers([10, 11], target_height=315, client=client)

    assert run(go()) == []


def test_fetch_covers_respects_the_concurrency_limit():
    state = {"now": 0, "peak": 0}

    async def handler(request):
        state["now"] += 1
        state["peak"] = max(state["peak"], state["now"])
        await asyncio.sleep(0.01)
        state["now"] -= 1
        return httpx.Response(404)

    async def go():
        async with mock_client(handler) as client:
            await covers.fetch_covers(list(range(40)), target_height=315, concurrency=4, client=client)

    run(go())
    assert 1 < state["peak"] <= 4


def test_build_wallpaper_end_to_end(monkeypatch):
    real_fetch = covers.fetch_covers

    async def fake_fetch(appids, *, target_height, **kwargs):
        def handler(request):
            return httpx.Response(200, content=jpeg_bytes())

        async with mock_client(handler) as client:
            return await real_fetch(appids, target_height=target_height, client=client)

    monkeypatch.setattr(covers, "fetch_covers", fake_fetch)

    data = run(wallpaper_job.build_wallpaper(list(range(1, 40)), 1280, 720, seed=5))

    image = Image.open(io.BytesIO(data))
    assert image.format == "JPEG" and image.size == (1280, 720)


def test_build_wallpaper_reports_when_no_cover_could_be_fetched(monkeypatch):
    async def nothing(appids, *, target_height, **kwargs):
        return []

    monkeypatch.setattr(covers, "fetch_covers", nothing)

    with pytest.raises(wallpaper_job.NoCoversError):
        run(wallpaper_job.build_wallpaper([1, 2, 3], 1280, 720, seed=1))