"""
Pictures in coding turns through the real ChatRunner (T6): read_file of an image by a vision model puts the picture on
its tool message, every later step of the turn and the second turn extend that request byte for byte (prompt-cache
contract) with the same picture; a screenshot pasted in a coding turn reaches the coding model itself when it has
vision; the router keeps a coding turn with pictures on a vision agent model, never on the loaded fast model.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from engine.agents.chat.runner import ChatRunner
from engine.llm.catalogue.model_registry import ModelInfo
from tests.unit.llm.context.test_turn_prefix_extension import (MODEL, RecordingModel, boundaries, call_chunk, drain,
                                                               extends, make_project, offline, text_chunk,
                                                               turn_request)


def write_png(path, size=(2400, 1600)):
    from PIL import Image

    Image.new("RGB", size, (200, 30, 30)).save(path)
    return path


def steps_of(requests):
    return [r for r in requests if r["kind"] == "step"]


def tool_messages_with_images(messages):
    return [m for m in messages if m.get("role") == "tool" and m.get("images")]


def test_vision_model_reads_an_image_and_a_second_turn_extends_the_first(services, tmp_path):
    model_info = ModelInfo(name=MODEL, capabilities=["tools", "vision"], context_length=65536)
    project = make_project(tmp_path)
    write_png(project / "screen.png")
    recorder = RecordingModel([
        call_chunk("read_file", {"path": "screen.png"}),
        text_chunk("The screenshot is a red rectangle: no error is shown."),
        text_chunk("It was 2400x1600 pixels."),                                    # turn 2
    ])
    offline(services, model_info, recorder, num_ctx=32768)
    conversation = services.conversations.create_conversation()
    cid = conversation["id"]
    services.conversations.update_conversation(cid, code_folder=str(project))
    runner = ChatRunner(services)

    async def scenario():
        first = await drain(runner.stream_turn(turn_request(cid, "Look at screen.png in the project: what is wrong?")))
        await asyncio.sleep(0)
        count = len(recorder.requests)
        second = await drain(runner.stream_turn(turn_request(cid, "How large was it?")))
        await asyncio.sleep(0)
        return first, second, count

    first, second, count = asyncio.run(scenario())
    for events in (first, second):
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
        assert events[-1]["type"] == "done"
    results = [e for e in first if e["type"] == "tool_result" and e["name"] == "read_file"]
    assert results and results[0]["ok"] and "2400x1600 px" in results[0]["output"]
    assert [a["kind"] for a in results[0]["attachments"]] == ["model_image"]

    steps = steps_of(recorder.requests[:count])
    assert len(steps) >= 2 and boundaries(steps) == []
    carried = tool_messages_with_images(steps[-1]["messages"])
    assert len(carried) == 1 and len(carried[0]["images"]) == 1
    assert "2400x1600 px" in carried[0]["content"]
    assert len(json.dumps(carried[0]["images"])) < 2_000_000                     # the downscaled copy, not the file

    # Turn 2 starts from exactly what turn 1 sent last, the picture included
    turn2 = steps_of(recorder.requests[count:])
    assert turn2 and extends(steps[-1]["messages"], turn2[0]["messages"])
    assert tool_messages_with_images(turn2[0]["messages"]) == carried

    stored = [m for m in services.conversations.list_messages(cid) if m["role"] == "tool"]
    assert [a["kind"] for a in stored[0]["attachments"]] == ["model_image"]


def test_screenshot_pasted_in_a_coding_turn_reaches_the_coding_model(services, tmp_path):
    model_info = ModelInfo(name=MODEL, capabilities=["tools", "vision"], context_length=65536)
    project = make_project(tmp_path)
    recorder = RecordingModel([text_chunk("The traceback in the screenshot points at slugify.")])
    offline(services, model_info, recorder, num_ctx=32768)
    conversation = services.conversations.create_conversation()
    cid = conversation["id"]
    services.conversations.update_conversation(cid, code_folder=str(project))
    shot = services.files.save_bytes(cid, "shot.png", write_png(tmp_path / "shot.png", (600, 400)).read_bytes())
    runner = ChatRunner(services)
    events = asyncio.run(drain(runner.stream_turn(turn_request(cid, "Fix the error in this screenshot",
                                                               attachment_ids=[shot["id"]]))))
    assert events[-1]["type"] == "done"
    steps = steps_of(recorder.requests)
    users = [m for m in steps[0]["messages"] if m["role"] == "user" and m.get("images")]
    assert len(users) == 1 and "shot.png" in users[0]["content"]


def test_router_keeps_a_coding_turn_with_pictures_on_a_vision_agent_model():
    from engine.agents.chat.preparation import _coding_sees_pictures
    from engine.llm.catalogue.model_router import REASON_CODING, RoutingDecision

    def services_with(capabilities):
        async def get(name):
            return ModelInfo(name=name, capabilities=capabilities)
        return SimpleNamespace(models=SimpleNamespace(get=get))

    picture = {"attachments": [{"kind": "image", "path": "/tmp/x.png"}]}
    coding = RoutingDecision("coder", REASON_CODING)
    assert asyncio.run(_coding_sees_pictures(services_with(["tools", "vision"]), coding, picture))
    assert not asyncio.run(_coding_sees_pictures(services_with(["tools"]), coding, picture))     # usual route
    assert not asyncio.run(_coding_sees_pictures(services_with(["tools", "vision"]), coding, {"attachments": []}))
    other = RoutingDecision("coder", "multi-step task")                       # not a coding turn: unchanged
    assert not asyncio.run(_coding_sees_pictures(services_with(["tools", "vision"]), other, picture))
