"""
A comment addressed to CarlEgid through the real engine's runtime routes (engine/api/routes/files/artifact_runtime.py,
comment_answer.py), under the response-contract guard, with a fake answer in place of the model: the owner's comment
with "@CarlEgid" answers "answering" at once and the answer then sits in the thread with the version it made; a
comment not addressed starts nothing; the switch off starts nothing.
"""

from __future__ import annotations

import time

from engine.assistant.artifacts import comment_answer
from engine.assistant.artifacts.runtime.comments import ArtifactComments, Author
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok


def test_a_comment_for_carlegid_is_answered_in_its_thread(isolated_settings, monkeypatch):
    calls = []

    async def fake_answer(services, viewer, artifact_id, thread_id, comment_id, limiter=None):
        calls.append(comment_id)
        reply = ArtifactComments(services.database).reply(artifact_id, thread_id, Author.assistant(), "Done: 2027.")
        comment_answer._link(services.database, reply["comments"][-1]["id"], artifact_id, thread_id, 2, "")

    monkeypatch.setattr(comment_answer, "answer", fake_answer)
    with _client() as client:
        created = _ok(client.post("/api/artifacts", json={"title": "Budget", "kind": "page", "capabilities": {"comments": True},
                                                          "files": [{"path": "index.html", "content": "<h1>2026</h1>"}]}))
        url = f"/api/artifacts/{created['id']}/runtime/comments"
        plain = _ok(client.post(url, json={"body": "Nice page"}))
        assert plain["answering"] is False and calls == []
        thread = _ok(client.post(url, json={"body": "@CarlEgid make it 2027", "anchor": {"selector": "h1"}}))
        assert thread["answering"] is True and thread["comments"][0]["version"] is None
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            threads = _ok(client.get(url))
            mine = [item for item in threads if item["id"] == thread["id"]][0]
            if len(mine["comments"]) == 2 and not mine["answering"]:
                break
            time.sleep(0.05)
        assert calls == [thread["comments"][0]["id"]]
        assert mine["comments"][1]["author_kind"] == "assistant" and mine["comments"][1]["version"] == 2
        client.app.state.services.settings.interface.artifact_comment_answers = False
        later = _ok(client.post(f"{url}/{thread['id']}/replies", json={"body": "@CarlEgid and the subtitle"}))
        assert later["answering"] is False and len(calls) == 1
