"""
"Open as artifact" through the real engine (engine/api/routes/files/artifact_offer.py, proactive.make_from_message),
under the response-contract guard: an answer of the caller's chat becomes an artifact of that chat at the first call,
the same artifact at the next one, its card saved on the answer; a user message, another chat's message, someone
else's chat and the switch off are refused.
"""

from __future__ import annotations

from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

ANSWER = "# Solar energy in Italy\n\n" + "Italy gets a lot of sun. " * 80


def test_an_answer_opens_as_an_artifact_of_its_chat(isolated_settings):
    with _client() as client:
        services = client.app.state.services
        chat = _ok(client.post("/api/conversations", json={"title": "Solar"}))["id"]
        services.conversations.add_message(chat, "user", "Tell me about solar energy in Italy")
        answer = services.conversations.add_message(chat, "assistant", ANSWER)["id"]
        url = f"/api/conversations/{chat}/messages/{answer}/artifact"
        made = _ok(client.post(url))
        assert made["created"] is True and made["kind"] == "document" and made["title"] == "Solar energy in Italy"
        again = _ok(client.post(url))
        assert again["artifact_id"] == made["artifact_id"] and again["created"] is False
        record = _ok(client.get(f"/api/artifacts/{made['artifact_id']}"))
        assert record["conversation_id"] == chat
        cards = [item for item in services.conversations.get_message(answer)["attachments"] if item.get("from_answer")]
        assert [card["id"] for card in cards] == [made["artifact_id"]]

        question = services.conversations.list_messages(chat)[0]["id"]
        assert client.post(f"/api/conversations/{chat}/messages/{question}/artifact").status_code == 404
        other = _ok(client.post("/api/conversations", json={}))["id"]
        assert client.post(f"/api/conversations/{other}/messages/{answer}/artifact").status_code == 404
        foreign = services.conversations.create_conversation(user_id="someone-else")["id"]
        theirs = services.conversations.add_message(foreign, "assistant", ANSWER)["id"]
        assert client.post(f"/api/conversations/{foreign}/messages/{theirs}/artifact").status_code == 404
        services.settings.interface.artifact_answer_offer = False
        assert client.post(url).status_code == 403


def test_a_deleted_copy_is_made_again(isolated_settings):
    with _client() as client:
        services = client.app.state.services
        chat = _ok(client.post("/api/conversations", json={}))["id"]
        answer = services.conversations.add_message(chat, "assistant", ANSWER)["id"]
        url = f"/api/conversations/{chat}/messages/{answer}/artifact"
        first = _ok(client.post(url))
        assert client.delete(f"/api/artifacts/{first['artifact_id']}").status_code in (200, 204)
        second = _ok(client.post(url))
        assert second["created"] is True and second["artifact_id"] != first["artifact_id"]
