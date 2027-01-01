"""L7.1 Open WebUI's answers (scripts/bench/openwebui_answers.py) against a scripted fake Open WebUI."""

from __future__ import annotations

import json

import httpx

from scripts.bench.openwebui_answers import OpenWebUI, run


def test_the_documents_go_into_one_collection_and_every_question_is_asked_with_it(tmp_path):
    (tmp_path / "a.txt").write_text("The invoice INV-7 is due on 3 May.")
    (tmp_path / "b.txt").write_text("The lease ends in March.")
    status = {"f1": ["pending", "completed"], "f2": ["completed"]}
    seen = {"added": [], "asked": [], "auth": set()}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"].add(request.headers.get("authorization"))
        path = request.url.path
        if path == "/api/v1/knowledge/create":
            return httpx.Response(200, json={"id": "k1"})
        if path == "/api/v1/files/":
            return httpx.Response(200, json={"id": "f1" if b"a.txt" in request.content else "f2"})
        if path.endswith("/process/status"):
            return httpx.Response(200, json={"status": status[path.split("/")[4]].pop(0)})
        if path == "/api/v1/knowledge/k1/file/add":
            seen["added"].append(json.loads(request.content)["file_id"])
            return httpx.Response(200, json={})
        if path == "/api/chat/completions":
            body = json.loads(request.content)
            seen["asked"].append((body["files"], body["temperature"], body["model"]))
            return httpx.Response(200, json={"choices": [{"message": {"content": "3 May"}}]})
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        answers = run(OpenWebUI(client, "http://owui", "secret"), tmp_path,
                      [{"id": "q1", "question": "When is INV-7 due?"}], "qwen3.5:4b", poll_s=0)
    assert answers == [{"id": "q1", "answer": "3 May"}]
    assert seen["added"] == ["f1", "f2"] and seen["auth"] == {"Bearer secret"}
    assert seen["asked"] == [([{"type": "collection", "id": "k1"}], 0, "qwen3.5:4b")]
