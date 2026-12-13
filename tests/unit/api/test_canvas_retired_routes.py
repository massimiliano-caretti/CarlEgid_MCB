"""
The old canvas documents through the real engine (docs/ARTIFACTS.md §9), under the response-contract guard: with
interface.canvas_documents off (the default) GET /api/canvas/{id} answers the document artifact the document was copied
into (the interface opens that), the runtime config says the canvas is off; on, the canvas answers as before.
"""

from __future__ import annotations

from engine.assistant.artifacts import canvas_migration
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok


def test_a_canvas_document_answers_its_artifact_with_the_old_canvas_off(isolated_settings):
    canvas_migration.reset_for_tests()
    with _client() as client:
        services = client.app.state.services
        chat = services.conversations.create_conversation()
        document = services.canvas.create(chat["id"], None, "Minutes", "# Minutes\n\nWe met.")
        assert _ok(client.get("/api/config"))["canvas_documents"] is False
        answer = _ok(client.get(f"/api/canvas/{document['id']}"))
        assert answer["content"] == "# Minutes\n\nWe met." and answer["artifact_id"]
        artifact = _ok(client.get(f"/api/artifacts/{answer['artifact_id']}"))
        assert artifact["kind"] == "document" and artifact["conversation_id"] == chat["id"]
        assert _ok(client.get(f"/api/canvas/{document['id']}"))["artifact_id"] == answer["artifact_id"]   # once
        listed = _ok(client.get("/api/artifacts", params={"conversation_id": chat["id"]}))["artifacts"]
        assert [item["id"] for item in listed] == [answer["artifact_id"]]
        services.settings.interface.canvas_documents = True
        assert _ok(client.get(f"/api/canvas/{document['id']}"))["artifact_id"] is None
        assert _ok(client.get("/api/config"))["canvas_documents"] is True
    canvas_migration.reset_for_tests()
