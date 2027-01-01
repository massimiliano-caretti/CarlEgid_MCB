"""
The artifacts origin (server.artifacts_port, docs/ARTIFACTS.md §2) through the real engine: its socket serves the
artifact pages only (any other path, method or a WebSocket 404), accepts no credential (Cookie, Authorization, a
?token=) and sets none; the owner's own page there drops the opaque sandbox, may be framed by the interface only and
carries the storage isolation first; a share link stays opaque; a bare address there opens nothing (not even from
this computer); a navigation at the engine's own address is sent on to the artifacts origin, a fetch is served as
before; the LAN gate and the Host check still apply.
"""

from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient

from engine.api.artifacts_origin import ARTIFACTS_SCOPE_KEY, ArtifactsOriginMiddleware, artifacts_base
from tests.unit.api.test_artifact_routes import PAGE
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

ORIGIN = "http://testserver:8782"
NAVIGATE = {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "iframe"}


def _origin_client(app, client=("127.0.0.1", 50001)) -> TestClient:
    return TestClient(app, base_url=ORIGIN, client=client)


def _get(client: TestClient, url: str, **kwargs):
    return client.get(url, follow_redirects=False, **kwargs)


def test_only_pages_answer_on_the_artifacts_origin_and_no_credential_goes_through(isolated_settings):
    with _client() as owner:
        created = _ok(owner.post("/api/artifacts", json=PAGE))
        pages = _origin_client(owner.app)
        for path in ("/api/health", "/api/artifacts", "/", "/index.html", "/runtime-config.json", "/ab"):
            assert _get(pages, path).status_code == 404, path
        assert pages.post(created["view_url"]).status_code == 404
        assert pages.put(created["view_url"]).status_code == 404
        session = owner.post("/api/auth/register", json={"username": "ada", "password": "segreta123-test-passphrase"}).json()["token"]
        # a session never opens a page there: the bare address is 404 even for the owner, from this computer
        assert _get(pages, f"/a/{created['id']}/", headers={"Authorization": f"Bearer {session}"}).status_code == 404
        assert _get(pages, f"/a/{created['id']}/?token={session}").status_code == 404
        served = _get(pages, created["view_url"], headers={"Cookie": "a=b"})
        assert served.status_code == 200 and "set-cookie" not in served.headers


def test_the_owners_page_drops_the_opaque_sandbox_with_the_isolation_first(isolated_settings):
    with _client() as owner:
        created = _ok(owner.post("/api/artifacts", json=PAGE))
        pages = _origin_client(owner.app)
        served = _get(pages, created["view_url"])
        policy = served.headers["content-security-policy"]
        assert served.status_code == 200 and not policy.startswith("sandbox") and "sandbox" not in policy
        assert "frame-ancestors http://testserver:8781" in policy and "'self'" not in policy.split("frame-ancestors")[1]
        assert "connect-src 'none'" in policy and "worker-src 'none'" in policy and "frame-src 'none'" in policy
        assert f"script-src {ORIGIN}/a/{created['id']}/ {ORIGIN}/a/_vendor/ 'unsafe-inline'" in policy
        assert served.text.startswith('<script data-carlegid-isolation="1">')
        assert served.text.index("data-carlegid-isolation") < served.text.index("data-carlegid-bridge")
        script = _get(pages, created["view_url"] + "app.js")
        assert script.status_code == 200 and "sandbox" not in script.headers["content-security-policy"]
        assert _get(pages, created["view_url"], headers={"If-None-Match": served.headers["etag"]}).status_code == 304


def test_a_share_link_stays_opaque_on_the_artifacts_origin(isolated_settings):
    with _client() as owner:
        created = _ok(owner.post("/api/artifacts", json=PAGE))
        shared = _ok(owner.post(f"/api/artifacts/{created['id']}/share", json={"visibility": "shared"}))
        lan = _origin_client(owner.app, client=("192.168.1.50", 50002))        # a LAN device without an account
        served = _get(lan, shared["share_url"])
        assert served.status_code == 200
        assert served.headers["content-security-policy"].startswith("sandbox allow-scripts")
        assert "data-carlegid-isolation" not in served.text
        assert _get(lan, created["view_url"]).status_code == 200                  # the key is the access, as before
        assert _get(lan, f"/a/{created['id']}/").status_code == 404
        # the gate still applies there: an Internet address is refused, a foreign Host name too (DNS rebinding)
        outside = _origin_client(owner.app, client=("8.8.8.8", 50003))
        assert _get(outside, shared["share_url"]).status_code == 403
        assert _get(lan, shared["share_url"], headers={"Host": "evil.example:8782"}).status_code == 403


def test_old_links_at_the_engine_are_sent_on_and_fetches_are_served_as_before(isolated_settings):
    with _client() as owner:
        created = _ok(owner.post("/api/artifacts", json=PAGE))
        moved = _get(owner, f"/a/{created['id']}/?x=1&view=no&token=t", headers=NAVIGATE)    # the owner by his session
        location = moved.headers["location"]
        assert moved.status_code == 307 and location.startswith(f"{ORIGIN}/a/{created['id']}/@") and location.endswith("/?x=1")
        assert _get(owner, created["view_url"], headers=NAVIGATE).headers["location"] == ORIGIN + created["view_url"]
        example = _get(owner, "/a/_example/focus_timer/", headers=NAVIGATE)
        assert example.status_code == 307 and example.headers["location"] == f"{ORIGIN}/a/_example/focus_timer/"
        fetched = _get(owner, created["view_url"], headers={"Sec-Fetch-Mode": "cors"})       # the interface's own fetch
        assert fetched.status_code == 200 and fetched.headers["content-security-policy"].startswith("sandbox")
        pages = _origin_client(owner.app)
        shown = _get(pages, "/a/_example/focus_timer/")
        assert shown.status_code == 200 and shown.headers["content-security-policy"].startswith("sandbox")


def test_off_the_artifacts_origin_is_the_old_behaviour(isolated_settings):
    with _client() as owner:
        owner.app.state.services.settings.server.artifacts_port = 0
        created = _ok(owner.post("/api/artifacts", json=PAGE))
        served = _get(owner, created["view_url"], headers=NAVIGATE)
        assert served.status_code == 200 and served.headers["content-security-policy"].startswith("sandbox")


def test_the_middleware_strips_credentials_and_cookies():
    seen = {}

    async def app(scope, receive, send):
        seen.update(scope)
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"set-cookie", b"s=1"), (b"content-type", b"text/plain")]})
        await send({"type": "http.response.body", "body": b"ok"})

    sent = []

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "GET", "path": "/a/x/@k/", "server": ("127.0.0.1", 8782),
             "query_string": b"token=abc&x=1", "headers": [(b"cookie", b"a=b"), (b"authorization", b"Bearer t"),
                                                           (b"x-carlegid-share", b"tok"), (b"accept", b"*/*")]}
    asyncio.run(ArtifactsOriginMiddleware(app, 8782)(scope, None, send))
    assert seen[ARTIFACTS_SCOPE_KEY] is True and seen["headers"] == [(b"accept", b"*/*")]
    assert seen["query_string"] == b"x=1" and sent[0]["headers"] == [(b"content-type", b"text/plain")]
    seen.clear()
    asyncio.run(ArtifactsOriginMiddleware(app, 8782)({**scope, "server": ("127.0.0.1", 8780)}, None, send))
    assert ARTIFACTS_SCOPE_KEY not in seen and (b"cookie", b"a=b") in seen["headers"]        # the engine's own port
    closed = []

    async def close(message):
        closed.append(message)

    asyncio.run(ArtifactsOriginMiddleware(app, 8782)({"type": "websocket", "path": "/a/x/", "server": ("h", 8782)},
                                                     None, close))
    assert closed == [{"type": "websocket.close", "code": 4404}]


def test_the_base_follows_the_host_and_the_tls():
    class Server:
        artifacts_port, interface_port, tls_enabled = 8782, 8781, True

    assert artifacts_base("192.168.1.10", Server) == "https://192.168.1.10:8782"
    assert artifacts_base("fe80::1", Server) == "https://[fe80::1]:8782"
    Server.artifacts_port = 0
    assert artifacts_base("localhost", Server) is None


REACT = {"title": "Dash", "kind": "react", "files": [{"path": "App.jsx", "content":
         'import { useState } from "react";\nexport default function App() { const [n] = useState(1); return <p>{n}</p>; }'}]}


def test_the_libraries_have_one_address_for_every_page_of_the_origin(isolated_settings):
    from engine.assistant.artifacts.kinds import vendored

    with _client() as owner:
        created = _ok(owner.post("/api/artifacts", json=REACT))
        pages = _origin_client(owner.app)
        served = _get(pages, created["view_url"])
        assert served.status_code == 200 and 'src="/a/_vendor/react.production.min.js"' in served.text
        assert 'src="_vendor/' not in served.text
        assert f"{ORIGIN}/a/_vendor/" in served.headers["content-security-policy"].split("script-src")[1].split(";")[0]
        library = _get(pages, "/a/_vendor/react.production.min.js")
        assert library.status_code == 200 and library.content == vendored.data("react")
        assert library.headers["cache-control"] == "public, max-age=31536000, immutable"
        for wrong in ("/a/_vendor/x/react.production.min.js", "/a/_vendor/secret.js", "/a/_vendor/", "/a/_vendor/App.jsx"):
            assert _get(pages, wrong).status_code == 404, wrong
        opaque = _get(owner, created["view_url"])                # the opaque page keeps its own relative copy
        assert 'src="_vendor/react.production.min.js"' in opaque.text


def test_a_notebooks_shared_code_editor_and_fonts_have_one_address(isolated_settings):
    """The CodiCEBook's kind code (kind_code.py), its CodeMirror (data-editor) and KaTeX's fonts come from the one
    shared address too: a second notebook downloads its own page only."""
    import json as _json

    from engine.assistant.artifacts.kinds import notebook, vendored
    from engine.formats import ipynb

    cells = _json.loads(ipynb.blank("python"))
    cells["cells"] = [{"cell_type": "markdown", "metadata": {}, "source": ["$x^2$"]}]
    with _client() as owner:
        created = _ok(owner.post("/api/artifacts", json={"title": "Nb", "kind": "notebook", "files": [
            {"path": "notebook.ipynb", "content": ipynb.dumps(cells)}]}))
        pages = _origin_client(owner.app)
        served = _get(pages, created["view_url"]).text
        code = notebook.page_code()
        for path in (code.script[0], code.style[0], vendored.path_of("codemirror"),
                     f"_vendor/{vendored.KATEX_FONTS[0]}"):
            name = path.removeprefix("_vendor/")
            assert f"/a/_vendor/{name}" in served and f'"{path}"' not in served and f"({path})" not in served, path
            shared = _get(pages, f"/a/_vendor/{name}")
            assert shared.status_code == 200 and shared.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert _get(pages, f"/a/_vendor/{vendored.KATEX_FONTS[0]}").headers["content-type"] == "font/woff2"
        assert _get(pages, f"/a/_vendor/{code.style[0].removeprefix('_vendor/')}").headers["content-type"].startswith(
            "text/css")
        for wrong in ("/a/_vendor/katex-0.16.11/fonts/../katex.min.css", "/a/_vendor/carlegid-notebook.0123456789abcdef.js"):
            assert _get(pages, wrong).status_code == 404, wrong
        opaque = _get(owner, created["view_url"]).text            # the opaque page keeps its own relative copies
        assert f'src="{code.script[0]}"' in opaque and f'data-editor="{vendored.path_of("codemirror")}"' in opaque


def test_the_owners_key_is_one_address_within_the_hour(tmp_path):
    from engine.assistant.artifacts.store import ArtifactStore, file_changes
    from engine.storage.database import Database

    database = Database(tmp_path / "main.db")
    store = ArtifactStore(database, tmp_path / "artifacts")
    record = store.get(store.create("u1", "Demo", file_changes([{"path": "index.html", "content": "<p>x</p>"}]))["id"])
    first = store.view_key(record, now=7201)                     # 7201 + 12 h, rounded up to the hour
    assert store.view_key(record, now=10800) == first != store.view_key(record, now=10801)
    assert first.startswith(f"{3 * 3600 + 12 * 3600}.")
    assert store.key_matches(record, store.view_key(record, now=7201), now=7201 + 12 * 3600)   # never under 12 h
    database.close()
