"""
SG-8 through the real paths: a stale file a recalled memory names reaches the model marked "[stale: ...]" in a real
ChatRunner turn with a scripted model (two turns: the second works too), the fresh one unchanged; the recall tool
marks the same way; the memory panel's routes report the stale memory and Ignore it for its text, the caller's own
memories only.
"""

from __future__ import annotations

import asyncio

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.llm.catalogue.model_registry import ModelInfo
from engine.memory.reference_checks import checker
from engine.tools.framework.base import ToolContext
from engine.tools.personal.memory import RecallTool
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok
from tests.unit.llm.context.test_turn_prefix_extension import MODEL, RecordingModel, drain, offline, text_chunk


def remember(services, content, name):
    return asyncio.run(services.long_term_memory.save(content, name.replace("-", " "), "project", name=name))


def recalling_all(services):
    async def search(query, top_k=6, min_similarity=0.0, user_id=None):
        return services.long_term_memory.list_all(user_id)
    services.long_term_memory.search = search


def model_text(request) -> str:
    return "\n".join(str(message.get("content")) for message in request["messages"])


def test_a_turn_sees_the_stale_reference_marked_and_the_fresh_one_unchanged(services, tmp_path):
    checker._results.clear()
    (tmp_path / "build.sh").write_text("echo ok\n")
    recorder = RecordingModel([text_chunk("First answer."), text_chunk("Second answer.")])
    offline(services, ModelInfo(name=MODEL, capabilities=["tools"], context_length=65536), recorder, num_ctx=32768)
    remember(services, f"The build script is {tmp_path}/build.sh and the old one was {tmp_path}/old_build.sh.",
             "build-scripts")
    recalling_all(services)
    runner = ChatRunner(services)
    cid = services.conversations.create_conversation()["id"]
    for text in ("How do I build the project?", "And the old script?"):
        start = len(recorder.requests)
        events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message=text, model=MODEL,
                                                                      language="en", verification="off"))))
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
        seen = model_text([r for r in recorder.requests[start:] if r["kind"] == "step"][0])
        assert f"{tmp_path}/old_build.sh [stale: no longer exists]" in seen
        assert f"{tmp_path}/build.sh and" in seen and f"{tmp_path}/build.sh [stale" not in seen
    stored = services.long_term_memory.list_all(None)[0]["content"]
    assert "[stale" not in stored                                         # the memory itself never changes


def test_the_switch_off_leaves_the_memories_as_before(services, tmp_path):
    checker._results.clear()
    recorder = RecordingModel([text_chunk("Answer.")])
    offline(services, ModelInfo(name=MODEL, capabilities=["tools"], context_length=65536), recorder, num_ctx=32768)
    services.settings.memory.reference_checks = False
    remember(services, f"The old script was {tmp_path}/old_build.sh.", "old-script")
    recalling_all(services)
    cid = services.conversations.create_conversation()["id"]
    asyncio.run(drain(ChatRunner(services).stream_turn(ChatTurnRequest(conversation_id=cid, message="Old script?",
                                                                       model=MODEL, verification="off"))))
    seen = model_text(recorder.of("step")[0])
    assert f"{tmp_path}/old_build.sh." in seen and "[stale" not in seen


def test_the_recall_tool_marks_too_and_never_for_a_network_user(services, tmp_path):
    checker._results.clear()
    remember(services, f"Config moved away from {tmp_path}/gone.yaml.", "config-place")
    recalling_all(services)

    async def emit(event):
        pass

    def recall(computer_access):
        context = ToolContext(conversation_id="c", model_name="m", services=services, emit=emit,
                              computer_access=computer_access)
        return asyncio.run(RecallTool().run({"query": "config"}, context)).output
    assert f"{tmp_path}/gone.yaml [stale: no longer exists]." in recall(True)
    assert "[stale" not in recall(False)


def test_the_panel_routes(isolated_settings, tmp_path):
    checker._results.clear()
    with _client() as client:
        services = client.app.state.services

        async def embed(model, texts):                  # far apart: two memories, never merged as duplicates
            return [[1.0, 0.0] if "Logs" in text else [0.0, 1.0] for text in texts]
        services.ollama.embed = embed
        mine = _ok(client.post("/api/memory", json={"content": f"Logs in {tmp_path}/gone.log", "description": "logs",
                                                    "type": "project"}))
        _ok(client.post("/api/memory", json={"content": "Likes cats.", "description": "pets", "type": "user"}))
        theirs = asyncio.run(services.long_term_memory.save(f"In {tmp_path}/x.txt", "x", "user", user_id="someone"))
        checks = _ok(client.get("/api/memory/checks"))
        assert checks["checked"] is True and list(checks["memories"]) == [mine["id"]]
        entry = checks["memories"][mine["id"]]
        assert entry["ignored"] is False and [(f["kind"], f["code"]) for f in entry["stale"]] == [("file", "file_missing")]
        assert _ok(client.post(f"/api/memory/{mine['id']}/checks/ignore"))["hash"] == entry["hash"]
        assert _ok(client.get("/api/memory/checks?fresh=true"))["memories"][mine["id"]]["ignored"] is True
        assert client.post(f"/api/memory/{theirs['id']}/checks/ignore").status_code == 404     # not the caller's
        # the file appears: a fresh check finds nothing stale any more
        (tmp_path / "gone.log").write_text("x")
        assert _ok(client.get("/api/memory/checks", params={"fresh": "true"}))["memories"] == {}
