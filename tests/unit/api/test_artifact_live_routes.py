"""
Live artifacts through the real engine (engine/api/routes/files/artifact_live.py, docs/ARTIFACTS.md §7), under the
response-contract guard: a version's page with its morph answer, the rendered comparison, another user's 404, the
live stream off with interface.artifact_live_push; the stream's generator itself: hello, a version, the access checked
again before each one, gone at a deletion.
"""

from __future__ import annotations

import asyncio

from engine.api.routes.files import artifact_live
from engine.assistant.artifacts import live_versions
from engine.assistant.artifacts.store import ArtifactNotFound
from tests.unit.api.test_artifact_routes import _register
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

LAN = ("192.168.1.50", 50001)
HTML = "<!doctype html><html><head></head><body><h1>Hello</h1><p>One</p></body></html>"


def test_page_and_visual_diff_answers(isolated_settings):
    with _client() as client:
        created = _ok(client.post("/api/artifacts", json={"title": "Demo", "kind": "page",
                                                          "files": [{"path": "index.html", "content": HTML}]}))
        artifact_id = created["id"]
        _ok(client.put(f"/api/artifacts/{artifact_id}", json={"files": [{"path": "index.html", "content": HTML.replace(
            "<p>One</p>", "<p>One</p><p>Two</p>")}]}))
        page = _ok(client.get(f"/api/artifacts/{artifact_id}/versions/2/page", params={"against": 1}))
        assert page["morph"] is True and page["scope"] == "" and "<p>Two</p>" in page["html"]
        diff = _ok(client.get(f"/api/artifacts/{artifact_id}/versions/2/visual-diff"))
        assert diff["supported"] and diff["counts"] == {"added": 1, "removed": 0, "changed": 0}
        assert '<p data-carlegid-diff="add">Two</p>' in diff["after"]
        assert client.get(f"/api/artifacts/{artifact_id}/versions/9/page").status_code == 404
        client.app.state.services.settings.interface.artifact_live_push = False
        try:
            assert client.get(f"/api/artifacts/{artifact_id}/live").status_code == 404
        finally:
            client.app.state.services.settings.interface.artifact_live_push = True


def test_another_account_gets_404(isolated_settings):
    with _client() as owner:
        created = _ok(owner.post("/api/artifacts", json={"title": "Mine", "kind": "page",
                                                        "files": [{"path": "index.html", "content": HTML}]}))
    from fastapi.testclient import TestClient
    from engine.main import create_app
    with TestClient(create_app(), client=LAN) as lan:
        headers = _register(lan, "other")
        for path in ("live", "versions/1/page", "versions/1/visual-diff"):
            assert lan.get(f"/api/artifacts/{created['id']}/{path}", headers=headers).status_code == 404, path


class FakeService:
    def __init__(self):
        self.allowed = True

    def get_as(self, artifact_id, viewer):
        if not self.allowed:
            raise ArtifactNotFound("no")
        return {"id": artifact_id}


def test_the_stream_tells_versions_while_the_viewer_may_see_them():
    service = FakeService()

    async def run():
        stream = artifact_live.updates(service, None, "a1", 3, keepalive_s=0.05)
        out = [await stream.__anext__()]                               # hello at once
        out.append(await stream.__anext__())                           # a keep-alive while nothing happens
        live_versions.FEED.announce("a1", 4, "assistant")
        out.append(await stream.__anext__())
        service.allowed = False                                        # no longer shared with him
        live_versions.FEED.announce("a1", 5, "user")
        out.append(await stream.__anext__())
        try:
            await stream.__anext__()
            ended = False
        except StopAsyncIteration:
            ended = True
        return out, ended, live_versions.FEED.count("a1")
    out, ended, listening = asyncio.run(run())
    assert out[0] == 'event: hello\ndata: {"version": 3}\n\n' and out[1] == ": keepalive\n\n"
    assert out[2] == 'event: version\ndata: {"version": 4, "author": "assistant"}\n\n'
    assert out[3].startswith("event: gone") and ended and listening == 0


def test_the_stream_ends_at_a_deletion():
    async def run():
        stream = artifact_live.updates(FakeService(), None, "a2", 1, keepalive_s=5)
        await stream.__anext__()
        live_versions.announce_deleted("a2")
        return await stream.__anext__()
    assert asyncio.run(run()) == 'event: gone\ndata: {"deleted": true}\n\n'
