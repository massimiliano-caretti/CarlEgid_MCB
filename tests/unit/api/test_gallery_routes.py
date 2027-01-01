"""
GET /api/gallery through the real engine (UNS-12), under the response-contract guard: the owner's page with its
counts and cursor, a signed-in network user seeing only his own chats and files, a bad request answered 400.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.unit.api.test_artifact_routes import LAN, _register
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok


def test_each_caller_sees_only_their_own(isolated_settings, tmp_path):
    with _client() as client:
        services = client.app.state.services
        mine = _ok(client.post("/api/conversations", json={"title": "Owner chat"}))
        services.conversations.add_message(mine["id"], "user", "hello")
        picture = tmp_path / "owner.png"
        picture.write_bytes(b"x")
        image = services.files.register(mine["id"], picture, origin="upload")
        headers = _register(client, "visitor")
        theirs = _ok(client.post("/api/conversations", json={"title": "Visitor chat"}, headers=headers))
        services.conversations.add_message(theirs["id"], "user", "hi")

        page = _ok(client.get("/api/gallery"))
        assert {item["id"] for item in page["items"]} == {mine["id"], image["id"]}
        assert page["counts"]["chat"] == 1 and page["counts"]["image"] == 1 and page["next"] is None
        first = _ok(client.get("/api/gallery", params={"kind": "image,chat", "limit": 1}))
        assert len(first["items"]) == 1 and first["next"]
        second = _ok(client.get("/api/gallery", params={"kind": "image,chat", "limit": 1, "cursor": first["next"]}))
        assert second["counts"] is None and {first["items"][0]["id"], second["items"][0]["id"]} == \
            {mine["id"], image["id"]}

        visitor = _ok(TestClient(client.app, client=LAN).get("/api/gallery", headers=headers))
        assert [item["id"] for item in visitor["items"]] == [theirs["id"]]

        assert client.get("/api/gallery", params={"kind": "nope"}).status_code == 400
        assert client.get("/api/gallery", params={"from": "someday"}).status_code == 400
        assert client.get("/api/gallery", params={"limit": 0}).status_code == 422
