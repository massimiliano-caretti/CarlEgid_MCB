"""
Byte ranges on an artifact's files (engine/api/routes/files/artifacts.py `_cached_response` + serving.byte_range): an
audio summary's player seeks with `Range: bytes=N-`, so every served file (a version's file, an asset, a shipped
example's file) answers one range with 206 and Content-Range, 416 outside the file, the whole file for If-Range with
another validator; the page's headers (CSP and the rest) stay as they are.
"""

from __future__ import annotations

import base64

from engine.assistant.artifacts import serving
from tests.unit.api.test_artifact_routes import _page
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

AUDIO = bytes(range(256)) * 40                    # 10 240 bytes standing in for an mp3


def test_the_range_header_is_read_as_rfc_9110_says():
    size = 1000
    assert serving.byte_range(None, size) is None and serving.byte_range("", size) is None
    assert serving.byte_range("bytes=0-99", size) == (0, 99)
    assert serving.byte_range("bytes=500-", size) == (500, 999)
    assert serving.byte_range("bytes=900-5000", size) == (900, 999)         # the end is clipped to the file
    assert serving.byte_range("bytes=-100", size) == (900, 999)             # the last 100 bytes
    assert serving.byte_range("bytes=-5000", size) == (0, 999)
    assert serving.byte_range(" bytes = 10 - 20 ", size) == (10, 20)
    assert serving.byte_range("bytes=1000-", size) is serving.UNSATISFIABLE
    assert serving.byte_range("bytes=-0", size) is serving.UNSATISFIABLE
    assert serving.byte_range("bytes=0-", 0) is serving.UNSATISFIABLE
    for ignored in ("bytes=0-1,5-6", "items=0-1", "bytes=5-2", "bytes=-", "bytes=a-b", "bytes=٢-"):
        assert serving.byte_range(ignored, size) is None, ignored
    tag = serving.etag(b"x")
    assert serving.range_allowed(None, tag) and serving.range_allowed(tag, tag)
    assert not serving.range_allowed('"other"', tag) and not serving.range_allowed(f"W/{tag}", tag)
    assert not serving.range_allowed("Wed, 21 Oct 2015 07:28:00 GMT", tag)


def _audio_page(client) -> str:
    created = _ok(client.post("/api/artifacts", json={"title": "Seek", "kind": "page", "files": [
        {"path": "index.html", "content": "<audio src='summary.mp3' controls></audio>" + "<p>x</p>" * 300},
        {"path": "summary.mp3", "base64": base64.b64encode(AUDIO).decode(), "type": "audio/mpeg"}]}))
    return _page(client, f"/a/{created['id']}/").headers["location"]


def test_a_file_answers_one_range_with_206(isolated_settings):
    with _client() as client:
        location = _audio_page(client)
        whole = _page(client, location + "summary.mp3")
        assert whole.status_code == 200 and whole.content == AUDIO and whole.headers["accept-ranges"] == "bytes"
        tag = whole.headers["etag"]
        part = _page(client, location + "summary.mp3", headers={"Range": "bytes=1000-1999"})
        assert part.status_code == 206 and part.content == AUDIO[1000:2000]
        assert part.headers["content-range"] == f"bytes 1000-1999/{len(AUDIO)}"
        assert part.headers["content-length"] == "1000" and part.headers["content-type"] == "audio/mpeg"
        assert part.headers["etag"] == tag and part.headers["accept-ranges"] == "bytes"
        for name in ("content-security-policy", "x-content-type-options", "referrer-policy", "cache-control",
                     "access-control-allow-origin"):
            assert part.headers[name] == whole.headers[name], name
        tail = _page(client, location + "summary.mp3", headers={"Range": "bytes=10000-"})
        assert tail.status_code == 206 and tail.content == AUDIO[10000:]
        last = _page(client, location + "summary.mp3", headers={"Range": "bytes=-40"})
        assert last.status_code == 206 and last.content == AUDIO[-40:]
        outside = _page(client, location + "summary.mp3", headers={"Range": f"bytes={len(AUDIO)}-"})
        assert outside.status_code == 416 and outside.content == b""
        assert outside.headers["content-range"] == f"bytes */{len(AUDIO)}"
        assert outside.headers["content-security-policy"] == whole.headers["content-security-policy"]
        several = _page(client, location + "summary.mp3", headers={"Range": "bytes=0-1,5-6"})
        assert several.status_code == 200 and several.content == AUDIO
        same = _page(client, location + "summary.mp3", headers={"Range": "bytes=0-9", "If-Range": tag})
        assert same.status_code == 206 and same.content == AUDIO[:10]
        changed = _page(client, location + "summary.mp3", headers={"Range": "bytes=0-9", "If-Range": '"older"'})
        assert changed.status_code == 200 and changed.content == AUDIO
        held = _page(client, location + "summary.mp3", headers={"Range": "bytes=0-9", "If-None-Match": tag})
        assert held.status_code == 304


def test_a_range_of_a_text_file_is_of_its_plain_bytes(isolated_settings):
    with _client() as client:
        location = _audio_page(client)
        plain = _page(client, location, headers={"Accept-Encoding": "identity"})
        part = _page(client, location, headers={"Accept-Encoding": "gzip", "Range": "bytes=0-99"})
        assert part.status_code == 206 and "content-encoding" not in part.headers
        assert part.content == plain.content[:100] and part.headers["etag"] == serving.etag(plain.content)
        assert part.headers["content-range"] == f"bytes 0-99/{len(plain.content)}"


def test_an_asset_and_an_example_answer_ranges_too(isolated_settings):
    with _client() as client:
        created = _ok(client.post("/api/artifacts", json={"title": "Asset", "kind": "page",
                                                          "files": [{"path": "index.html", "content": "<p>x</p>"}]}))
        asset = _ok(client.post(f"/api/artifacts/{created['id']}/assets",
                                files={"file": ("voice.mp3", AUDIO, "audio/mpeg")}))
        address = _page(client, asset["url"]).headers["location"]
        part = _page(client, address, headers={"Range": "bytes=256-511"})
        assert part.status_code == 206 and part.content == AUDIO[256:512]
        assert part.headers["cache-control"] == "private, max-age=31536000, immutable"
        examples = _ok(client.get("/api/artifacts/examples"))["examples"]
        frame = next(item["frame_url"] for item in examples if item.get("frame_url"))
        page = _page(client, frame)
        assert page.status_code == 200 and page.headers["accept-ranges"] == "bytes"
        head = _page(client, frame, headers={"Range": "bytes=0-14", "Accept-Encoding": "identity"})
        assert head.status_code == 206 and head.content == page.content[:15]


def test_download_asks_for_an_attachment_never_for_a_page(isolated_settings):
    with _client() as client:
        location = _audio_page(client)
        saved = _page(client, location + "summary.mp3?download=1")
        assert saved.status_code == 200 and saved.content == AUDIO
        assert saved.headers["content-disposition"] == 'attachment; filename="summary.mp3"'
        assert "content-disposition" not in _page(client, location + "summary.mp3").headers
        assert "content-disposition" not in _page(client, location + "?download=1").headers
        example = _page(client, "/a/_example/water_cycle_audio/summary.mp3?download=1")
        assert example.headers["content-disposition"] == 'attachment; filename="summary.mp3"'
