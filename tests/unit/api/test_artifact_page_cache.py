"""
Serving a react artifact (engine/api/routes/files/artifacts.py + serving.py): the vendored libraries, the compiled
component and the assets are immutable in the browser's cache, the page is revalidated (ETag, 304 when unchanged), so
a second open transfers almost nothing; the Claude-style aliases (window.claude, window.fs) only for the
capabilities the artifact declared.
"""

from __future__ import annotations

from engine.assistant.artifacts import serving
from engine.assistant.artifacts.runtime import compat
from tests.unit.api.test_artifact_routes import _page
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

APP = ('import { Camera } from "lucide-react";\n'
       'export default function App() { return <div className="flex gap-2 p-4"><Camera /></div>; }\n')


def test_cache_rules():
    assert serving.cache_control("_vendor/react.production.min.js") == "public, max-age=31536000, immutable"
    assert serving.cache_control("_build/app.0123.js") == "private, max-age=31536000, immutable"
    assert serving.cache_control("", asset=True) == "private, max-age=31536000, immutable"
    assert serving.cache_control("index.html") == serving.cache_control("App.jsx") == "private, no-cache"
    tag = serving.etag(b"x")
    assert serving.not_modified(tag, tag) and serving.not_modified(f'W/{tag}, "other"', tag)
    assert not serving.not_modified('"other"', tag) and not serving.not_modified(None, tag)


def test_a_second_open_transfers_only_revalidations(isolated_settings):
    with _client() as client:
        created = _ok(client.post("/api/artifacts", json={"title": "Icon", "kind": "react",
                                                          "files": [{"path": "App.jsx", "content": APP}]}))
        location = _page(client, f"/a/{created['id']}/").headers["location"]
        page = _page(client, location)
        assert page.status_code == 200 and page.headers["cache-control"] == "private, no-cache"
        assert "lucide-react-0.577.0.min.js" in page.text and ".gap-2 { gap: 0.5rem; }" in page.text
        assert "data-carlegid-compat" not in page.text                     # no ask, no chat_files declared
        again = _page(client, location, headers={"If-None-Match": page.headers["etag"]})
        assert again.status_code == 304 and again.content == b""
        library = _page(client, location + "_vendor/lucide-react-0.577.0.min.js")
        assert library.status_code == 200 and library.headers["cache-control"].endswith("immutable")
        expected = serving.etag(library.content)                                # httpx asks for gzip and unpacks it
        if library.headers.get("content-encoding") == "gzip":
            expected = serving.gzip_tag(expected)
        assert library.headers["etag"] == expected
        built = [part.split('"')[0] for part in page.text.split('src="_build/')[1:]]
        if built:                                                              # Node.js here: compiled at publish
            compiled = _page(client, location + "_build/" + built[0])
            assert compiled.status_code == 200 and compiled.headers["cache-control"].startswith("private, max-age")


def test_text_files_travel_gzipped(isolated_settings):
    """A text file of 1 KiB or more goes out gzipped to a browser that accepts it, under its own ETag (304 on it);
    a browser that does not accept gzip gets the plain bytes and the plain ETag."""
    with _client() as client:
        created = _ok(client.post("/api/artifacts", json={"title": "Sheet", "kind": "spreadsheet"}))
        location = _page(client, f"/a/{created['id']}/").headers["location"]
        packed = _page(client, location, headers={"Accept-Encoding": "gzip"})
        plain = _page(client, location, headers={"Accept-Encoding": "identity"})
        assert packed.headers["content-encoding"] == "gzip" and "content-encoding" not in plain.headers
        assert packed.content == plain.content and len(plain.content) > 100_000          # httpx unpacks the gzip
        assert int(packed.headers["content-length"]) < len(plain.content) // 3
        assert "Accept-Encoding" in packed.headers["vary"] and "Accept-Encoding" in plain.headers["vary"]
        assert plain.headers["etag"] == serving.etag(plain.content)
        assert packed.headers["etag"] == serving.gzip_tag(plain.headers["etag"])
        again = _page(client, location, headers={"Accept-Encoding": "gzip", "If-None-Match": packed.headers["etag"]})
        assert again.status_code == 304
    assert not serving.accepts_gzip(b"x" * 500, "text/html", "gzip")                    # too small to be worth it
    assert not serving.accepts_gzip(b"x" * 5000, "image/png", "gzip")                   # already compressed
    assert serving.accepts_gzip(b"x" * 5000, "text/html", "br, gzip;q=0.8")


def test_the_aliases_follow_the_declaration(isolated_settings):
    assert compat.script({}) == "" and compat.inject("<p>", ["db"]) == "<p>"
    both = compat.script({"ask": True, "chat_files": True})
    assert "window.claude" in both and "window.fs" in both and "carlegid.files.read" in both
    assert "window.fs" not in compat.script(["ask"]) and "window.claude" not in compat.script(["chat_files"])
    with _client() as client:
        created = _ok(client.post("/api/artifacts", json={"title": "Ask", "kind": "page", "capabilities": ["ask"],
                                                          "files": [{"path": "index.html",
                                                                     "content": "<html><head></head><p>Hi</p>"}]}))
        location = _page(client, f"/a/{created['id']}/").headers["location"]
        text = _page(client, location).text
        assert text.index("data-carlegid-bridge") < text.index("data-carlegid-compat") < text.index("<p>Hi")
        assert "window.claude" in text and "window.fs" not in text
