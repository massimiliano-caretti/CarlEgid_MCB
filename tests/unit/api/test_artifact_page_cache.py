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
        assert library.headers["etag"] == serving.etag(library.content)
        built = [part.split('"')[0] for part in page.text.split('src="_build/')[1:]]
        if built:                                                              # Node.js here: compiled at publish
            compiled = _page(client, location + "_build/" + built[0])
            assert compiled.status_code == 200 and compiled.headers["cache-control"].startswith("private, max-age")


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
