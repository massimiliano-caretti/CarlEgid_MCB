"""Bounded downloads (engine/core/platform/bounded_download.py): never past the limit, never a half file."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from engine.core.platform import bounded_download as bd


def _client(body: bytes, status: int = 200, headers: dict | None = None, chunk: int = 4, served: list | None = None):
    def stream():
        for start in range(0, len(body), chunk):
            if served is not None:
                served.append(start)
            yield body[start:start + chunk]

    class Body(httpx.SyncByteStream):
        def __iter__(self):
            return stream()

    class AsyncBody(httpx.AsyncByteStream):
        async def __aiter__(self):
            for part in stream():
                yield part

    def handler(request):
        return httpx.Response(status, headers=headers or {}, stream=AsyncBody())

    def sync_handler(request):
        return httpx.Response(status, headers=headers or {}, stream=Body())

    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), httpx.Client(transport=httpx.MockTransport(sync_handler))


async def _read(client, function, *args):
    async with client:
        async with client.stream("GET", "http://x.example/") as response:
            return await function(response, *args)


def test_read_limited_counts_the_stream_and_stops_past_the_cap():
    served = []
    client, sync = _client(b"0123456789", served=served)
    assert asyncio.run(_read(client, bd.read_limited, 10)) == b"0123456789"
    served.clear()
    client, _ = _client(b"0123456789" * 10, served=served)
    with pytest.raises(bd.DownloadTooLarge) as caught:
        asyncio.run(_read(client, bd.read_limited, 10))
    assert caught.value.limit == 10 and len(served) < 10                # the rest was never read
    with sync, sync.stream("GET", "http://x.example/") as response:
        assert bd.read_limited_sync(response, 10) == b"0123456789"


def test_the_declared_size_refuses_at_once_but_not_for_compressed_bodies():
    served = []
    client, _ = _client(b"abc", headers={"Content-Length": "999"}, served=served)
    with pytest.raises(bd.DownloadTooLarge) as caught:
        asyncio.run(_read(client, bd.read_limited, 10))
    assert caught.value.size == 999 and served == []
    response = httpx.Response(200, headers={"Content-Length": "999", "Content-Encoding": "gzip"})
    assert bd.declared_size(response) is None
    assert bd.declared_size(httpx.Response(200, headers={"Content-Length": "x"})) is None


def test_read_truncated_keeps_exactly_the_cap():
    client, _ = _client(b"0123456789")
    assert asyncio.run(_read(client, bd.read_truncated, 6, 4)) == (b"012345", True)
    client, _ = _client(b"0123")
    assert asyncio.run(_read(client, bd.read_truncated, 6, 4)) == (b"0123", False)


def test_download_to_file_moves_in_place_and_leaves_nothing_on_failure(tmp_path):
    target = tmp_path / "out" / "file.bin"

    async def run(client, **options):
        async with client:
            return await bd.download_to_file(client, "http://x.example/f", target, **options)

    client, _ = _client(b"payload")
    assert asyncio.run(run(client, max_bytes=100)) == (target, 7) and target.read_bytes() == b"payload"
    target.unlink()

    client, _ = _client(b"payload" * 100)
    with pytest.raises(bd.DownloadTooLarge):
        asyncio.run(run(client, max_bytes=100))
    client, _ = _client(b"x", status=404)
    with pytest.raises(bd.DownloadStatusError) as caught:
        asyncio.run(run(client, max_bytes=100, ok_status={200}))
    assert caught.value.status == 404
    client, _ = _client(b"x", status=500)
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(run(client, max_bytes=100))

    def refuse(path):
        raise ValueError("not a zip")
    client, _ = _client(b"payload")
    with pytest.raises(ValueError, match="not a zip"):
        asyncio.run(run(client, max_bytes=100, validate=refuse))
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == []      # no half file, no target


def test_download_to_file_with_a_target_chosen_at_the_end(tmp_path):
    partial = tmp_path / ".x.part"

    async def run():
        client, _ = _client(b"abc")
        async with client:
            return await bd.download_to_file(client, "http://x.example/", lambda: tmp_path / "late.bin",
                                             max_bytes=10, partial=partial)
    assert asyncio.run(run()) == (tmp_path / "late.bin", 3) and not partial.exists()
    with pytest.raises(ValueError):
        asyncio.run(bd.download_to_file(None, "http://x.example/", lambda: tmp_path / "y", max_bytes=1))


def test_download_file_can_be_pinned(tmp_path, monkeypatch):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, content=b"data")
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda **options: httpx.MockTransport(handler))

    async def check(url):
        return None, "93.184.216.34"
    result = asyncio.run(bd.download_file("https://files.example/a.bin", tmp_path / "a.bin", max_bytes=10, check=check))
    assert result == (tmp_path / "a.bin", 4)
    assert seen[0].url.host == "93.184.216.34" and seen[0].headers["host"] == "files.example"
