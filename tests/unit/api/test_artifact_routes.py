"""
Artifacts through the real engine (docs/ARTIFACTS.md §2-3), under the response-contract guard: the owner's API, a
conflict answer, the sandboxed page with its Content-Security-Policy (network CDNs only with
interface.html_preview_network), a Markdown document rendered with its HTML escaped, another user's 404, a share link
that a LAN device without an account opens and that rotation revokes, no path traversal through the address, the
size limit.
"""

from __future__ import annotations

import base64

from fastapi.testclient import TestClient

from engine.assistant.artifacts import store as store_module
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

LAN = ("192.168.1.50", 50001)
PAGE = {"title": "Demo", "kind": "page", "files": [{"path": "index.html", "content": "<h1>Hi</h1><script src='app.js'></script>"},
                                                   {"path": "app.js", "content": "console.log(1)"}]}


def _register(client: TestClient, name: str) -> dict:
    body = _ok(client.post("/api/auth/register", json={"username": name, "password": "segreta123-test-passphrase"}))
    return {"Authorization": f"Bearer {body['token']}"}


def _page(client: TestClient, url: str, **kwargs):
    return client.get(url, follow_redirects=False, **kwargs)


def test_owner_api_versions_conflict_restore_diff_pin_files_delete(isolated_settings):
    with _client() as client:
        created = _ok(client.post("/api/artifacts", json=PAGE))
        artifact_id = created["id"]
        assert created["current_version"] == 1 and created["visibility"] == "private" and created["share_url"] == ""
        assert created["url"] == f"/a/{artifact_id}/" and created["view_url"].startswith(f"/a/{artifact_id}/@")
        assert [v["author"] for v in created["versions"]] == ["user"]
        updated = _ok(client.put(f"/api/artifacts/{artifact_id}", json={
            "files": [{"path": "index.html", "content": "<h1>Bye</h1>"}, {"path": "app.js", "content": None}],
            "label": "second", "base_version": 1}))
        assert updated["current_version"] == 2
        stale = client.put(f"/api/artifacts/{artifact_id}", json={            # the same line changed meanwhile
            "files": [{"path": "index.html", "content": "<h1>Ciao</h1>"}], "base_version": 1})
        conflict = stale.json()["detail"]
        assert stale.status_code == 409 and conflict["current_version"] == 2
        assert conflict["conflicts"] == [{"path": "index.html", "lines": [[1, 1]]}]
        assert _ok(client.post(f"/api/artifacts/{artifact_id}/restore", json={"version": 1}))["current_version"] == 3
        diff = _ok(client.get(f"/api/artifacts/{artifact_id}/versions/2/diff"))
        assert diff["against"] == 1 and "+<h1>Bye</h1>" in diff["diff"]
        assert _ok(client.post(f"/api/artifacts/{artifact_id}/pin"))["pinned"] is True
        assert _ok(client.get("/api/artifacts", params={"pinned": True}))["artifacts"][0]["id"] == artifact_id
        assert _ok(client.post(f"/api/artifacts/{artifact_id}/unpin"))["pinned"] is False
        files = _ok(client.get(f"/api/artifacts/{artifact_id}/files", params={"version": 2}))
        assert [f["path"] for f in files["files"]] == ["index.html"] and files["entry"] == "index.html"
        record = _ok(client.get(f"/api/artifacts/{artifact_id}"))
        assert [v["version"] for v in record["versions"]] == [3, 2, 1] and "share_token" not in record
        assert _ok(client.delete(f"/api/artifacts/{artifact_id}")) == {"deleted": True}
        assert client.get(f"/api/artifacts/{artifact_id}").status_code == 404
        assert _ok(client.get("/api/artifacts"))["artifacts"] == []


def test_the_page_is_sandboxed_with_a_strict_policy(isolated_settings):
    with _client() as client:
        created = _ok(client.post("/api/artifacts", json=PAGE))
        artifact_id = created["id"]
        moved = _page(client, f"/a/{artifact_id}/")                 # the owner by his session: on to his key
        assert moved.status_code == 307 and moved.headers["location"].startswith(f"/a/{artifact_id}/@")
        served = _page(client, moved.headers["location"])
        assert served.status_code == 200 and served.text.startswith("<script data-carlegid-bridge") and "</script><h1>Hi</h1>" in served.text
        policy = served.headers["content-security-policy"]
        assert policy.startswith("sandbox allow-scripts") and "allow-same-origin" not in policy
        assert "connect-src 'none'" in policy and "default-src 'none'" in policy
        assert f"script-src http://testserver/a/{artifact_id}/ 'unsafe-inline';" in policy
        assert "cdnjs" not in policy and "jsdelivr" not in policy
        assert served.headers["x-content-type-options"] == "nosniff"
        script = _page(client, moved.headers["location"] + "app.js")
        assert script.status_code == 200 and script.headers["content-type"].startswith("text/javascript")
        client.app.state.services.settings.interface.html_preview_network = True
        try:
            networked = _page(client, moved.headers["location"]).headers["content-security-policy"]
        finally:
            client.app.state.services.settings.interface.html_preview_network = False
        assert "https://cdnjs.cloudflare.com" in networked and "https://unpkg.com" in networked
        assert "connect-src 'none'" in networked


def test_a_markdown_document_is_rendered_with_its_html_escaped(isolated_settings):
    with _client() as client:
        created = _ok(client.post("/api/artifacts", json={"title": "Notes", "kind": "document", "files": [
            {"path": "index.md", "content": "# Title\n\n<script>alert(1)</script>\n\n[x](javascript:alert(1))"}]}))
        assert created["frame_url"] == created["view_url"]
        key = created["view_url"].split("@", 1)[1].rstrip("/")
        lan = TestClient(client.app, client=LAN)
        moved = _page(lan, f"/a/{created['id']}/?view={key}")       # no session: the key alone, then the path form
        assert moved.status_code == 307 and moved.headers["location"] == created["view_url"]
        assert _page(lan, f"/a/{created['id']}/?view=wrong").status_code == 404
        served = _page(lan, created["view_url"])
        assert served.status_code == 200 and served.headers["content-type"].startswith("text/html")
        assert '<h1 id="title">Title</h1>' in served.text and "<script>alert" not in served.text
        assert 'href="javascript:' not in served.text and "prefers-color-scheme: dark" in served.text
        assert served.text.index("window.carlegid") < served.text.index("<h1")      # ART-C's bridge, first


def test_another_user_gets_404_and_a_share_link_opens_until_rotated(isolated_settings):
    with _client() as client:
        _register(client, "owner")                                  # the first local account: the owner
        lan = TestClient(client.app, client=LAN)
        other = _register(lan, "other")
        created = _ok(client.post("/api/artifacts", json=PAGE))
        artifact_id = created["id"]
        for method, path in (("get", f"/api/artifacts/{artifact_id}"), ("delete", f"/api/artifacts/{artifact_id}"),
                             ("post", f"/api/artifacts/{artifact_id}/pin"), ("get", f"/api/artifacts/{artifact_id}/files")):
            assert getattr(lan, method)(path, headers=other).status_code == 404, path
        assert lan.put(f"/api/artifacts/{artifact_id}", json={"files": []}, headers=other).status_code == 404
        assert lan.post(f"/api/artifacts/{artifact_id}/share", json={"visibility": "shared"},
                        headers=other).status_code == 404
        assert _ok(lan.get("/api/artifacts", headers=other))["artifacts"] == []
        for headers in (other, {}):                                 # private: nobody but the owner
            assert _page(lan, f"/a/{artifact_id}/", headers=headers).status_code == 404
            assert _page(lan, f"/a/{artifact_id}/@guess/", headers=headers).status_code == 404
        shared = _ok(client.post(f"/api/artifacts/{artifact_id}/share", json={"visibility": "shared"}))
        opened = _page(lan, shared["share_url"])                     # a LAN device with no account: the link is the key
        assert opened.status_code == 200 and "<h1>Hi</h1>" in opened.text
        assert _page(lan, shared["share_url"] + "app.js").status_code == 200
        rotated = _ok(client.post(f"/api/artifacts/{artifact_id}/share", json={"visibility": "shared", "rotate": True}))
        assert rotated["share_url"] != shared["share_url"]
        assert _page(lan, shared["share_url"]).status_code == 404
        assert _page(lan, rotated["share_url"]).status_code == 200
        _ok(client.post(f"/api/artifacts/{artifact_id}/share", json={"visibility": "private"}))
        assert _page(lan, rotated["share_url"]).status_code == 404


def test_no_path_traversal_through_the_address(isolated_settings):
    with _client() as client:
        created = _ok(client.post("/api/artifacts", json=PAGE))
        base = created["view_url"]
        for tail in ("%2e%2e/%2e%2e/config/settings.yaml", "..%2f..%2fmain.db", "%2Fetc%2Fpasswd", "missing.js",
                     "v/99/index.html", "v/abc/", "_assets/nothing", "app.js%00.html"):
            assert _page(client, base + tail).status_code == 404, tail
        refused = client.post("/api/artifacts", json={"title": "x", "files": [{"path": "../evil.html", "content": "x"}]})
        assert refused.status_code == 400


def test_size_limit_and_assets(isolated_settings, monkeypatch):
    with _client() as client:
        monkeypatch.setattr(store_module, "MAX_TEXT_FILE_BYTES", 64)
        too_big = client.post("/api/artifacts", json={"title": "Big", "files": [{"path": "index.html", "content": "x" * 65}]})
        assert too_big.status_code == 413
        created = _ok(client.post("/api/artifacts", json=PAGE))
        png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")
        asset = _ok(client.post(f"/api/artifacts/{created['id']}/assets", files={"file": ("dot.png", png, "image/png")}))
        assert asset["type"] == "image/png" and asset["size"] == len(png)
        moved = _page(client, asset["url"])
        served = _page(client, moved.headers["location"])
        assert served.status_code == 200 and served.content == png
        html_asset = client.post(f"/api/artifacts/{created['id']}/assets", files={"file": ("x.html", b"<p>", "text/html")})
        assert html_asset.status_code == 400


def test_the_chat_list_and_the_source_of_a_file_as_stored(isolated_settings):
    with _client() as client:
        in_chat = _ok(client.post("/api/artifacts", json={**PAGE, "conversation_id": "chat_1"}))
        _ok(client.post("/api/artifacts", json={**PAGE, "title": "Elsewhere"}))
        listed = _ok(client.get("/api/artifacts", params={"conversation_id": "chat_1"}))["artifacts"]
        assert [item["id"] for item in listed] == [in_chat["id"]] and listed[0]["conversation_id"] == "chat_1"
        assert _ok(client.get("/api/artifacts", params={"conversation_id": "other"}))["artifacts"] == []
        assert len(_ok(client.get("/api/artifacts"))["artifacts"]) == 2
        source = _ok(client.get(f"/api/artifacts/{in_chat['id']}/source"))
        assert source["path"] == "index.html" and source["content"] == PAGE["files"][0]["content"]
        assert "carlegid-bridge" not in source["content"] and "artifact" not in source   # as stored, no record
        script = _ok(client.get(f"/api/artifacts/{in_chat['id']}/source", params={"path": "app.js", "version": 1}))
        assert script["content"] == "console.log(1)" and script["truncated"] is False
        assert client.get(f"/api/artifacts/{in_chat['id']}/source", params={"path": "nope.js"}).status_code == 400
        other = _register(client, "someone")
        assert client.get(f"/api/artifacts/{in_chat['id']}/source", headers=other).status_code == 404


def test_the_fix_route_stops_past_the_attempt_limit_without_a_model_call(isolated_settings):
    with _client() as client:
        artifact_id = _ok(client.post("/api/artifacts", json=PAGE))["id"]
        fix = f"/api/artifacts/{artifact_id}/fix"
        stopped = _ok(client.post(fix, json={"error": "x is not defined", "attempt": 9}))
        assert stopped["ok"] is False and stopped["max_attempts"] == 2
        assert stopped["message"] == "Stopped after 2 attempts" and stopped["message_key"] == "Stopped after {count} attempts"
        assert client.post("/api/artifacts/" + "0" * 32 + "/fix", json={"error": "x"}).status_code == 404
        other = _register(client, "someone")
        assert client.post(fix, json={"error": "x"}, headers=other).status_code == 404
