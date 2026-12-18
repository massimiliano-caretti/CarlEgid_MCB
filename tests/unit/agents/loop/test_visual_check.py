"""
The visual check of an image a script made (engine/agents/loop/visual_check.py, agent.visual_check on: owner
2026-11-25). The live case, a person's chat: a Pillow script drew a white canvas of sand-coloured triangles for "a
snowy mountain" and the answer followed with nobody looking at it.

Rules (a fake loop): which calls are looked at, the image as the judge reads it, the verdict, the judge chosen, the
bounds. Through the real ChatRunner (a scripted model with vision and thinking, a fake run_python that paints a PNG, a
fake judge): a low score asks ONE repair (the first image kept, the next step thinks), the repaired image is judged
the same way and the better one presented; the look extends the turn's own request (the prompt cache holds); the
next turn of the chat has no look; the switch off = no look at all.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.agents.loop import visual_check as vc
from engine.llm.catalogue.model_registry import ModelInfo
from engine.tools.code.execution import RunPythonTool
from engine.tools.code.python_session import PythonSessionTool
from engine.tools.framework.base import Tool, ToolResult
from engine.tools.media.generation import GenerateImageTool
from tests.support.reliability_chat import MODEL, call_chunk, drain, final_chunk, offline

LIVE = "voglio un immagine di una montagna innevata  costruiscila scrivendola in python"


def _png(path: Path, colour=(255, 255, 255), size=(64, 48)) -> Path:
    Image.new("RGB", size, colour).save(path)
    return path


# --------------------------------------------------------------------------- #
# Rules, on a fake loop
# --------------------------------------------------------------------------- #

class Trace:
    def __init__(self):
        self.events = []

    def event(self, kind, text="", problem=True, **data):
        self.events.append((kind, text, data))


def _loop(tmp_path, request=LIVE, vision=True, answers=None, setting=True, program=True, delay=0.0):
    sent = []

    async def chat(model, messages, tools=None, think=None, options=None, format=None, **kwargs):
        sent.append({"model": model, "messages": messages, "tools": tools, "think": think, "options": options,
                     "format": format})
        await asyncio.sleep(delay)
        return {"content": (answers or []).pop(0) if answers else ""}

    notes, statuses = [], []

    async def status(text):
        statuses.append(text)

    agent = SimpleNamespace(visual_check=setting, visual_check_min_score=4, visual_check_timeout_s=5.0,
                            visual_check_max_tokens=200, visual_check_image_side=1024)
    services = SimpleNamespace(settings=SimpleNamespace(agent=agent), residency=None, vision=None,
                               ollama=SimpleNamespace(chat=chat, gpu=SimpleNamespace(generation_busy=False)))
    model = SimpleNamespace(name="m-vision", has_vision=vision)
    loop = SimpleNamespace(_services=services, _config=SimpleNamespace(model=model, stream_to_user=True, program=program),
                           _ctx=SimpleNamespace(plan_mode=False, status=status), _trace=Trace(), echo_request=request,
                           _request_text="", _last_request=([{"role": "system", "content": "S"},
                                                             {"role": "user", "content": request}], {"num_ctx": 8192}),
                           _tool_schemas=lambda: [{"type": "function", "function": {"name": "run_python"}}],
                           _think_mode=lambda: "adaptive", add_note=notes.append,
                           _tools={tool.name: tool for tool in (RunPythonTool, PythonSessionTool, GenerateImageTool)})
    return loop, sent, notes


def _verdict(score, defects=("white background",), fix="paint a sky gradient",
             description="Una montagna innevata sotto un cielo azzurro."):
    return json.dumps({"description": description, "score": score, "shows_request": score >= 3,
                       "defects": list(defects), "fix": fix})


def test_only_a_successful_script_call_with_an_image_is_looked_at(tmp_path):
    image = _png(tmp_path / "a.png")
    loop, _, _ = _loop(tmp_path)
    script = {"name": "run_python"}
    assert vc.images_to_check(loop, {"name": "read_file"}, ToolResult("x", files=[image])) == []
    assert vc.images_to_check(loop, script, ToolResult("x", ok=False, files=[image])) == []
    assert vc.images_to_check(loop, script, ToolResult("x", files=[tmp_path / "data.csv"])) == []
    assert vc.images_to_check(loop, script, ToolResult("x", files=[image])) == [image]
    assert vc.images_to_check(loop, {"name": "python_session"}, ToolResult("x", files=[image])) == [image]
    off, _, _ = _loop(tmp_path, setting=False)
    assert vc.images_to_check(off, script, ToolResult("x", files=[image])) == []
    chart, _, _ = _loop(tmp_path, request="analizza queste vendite", program=False)
    assert vc.images_to_check(chart, script, ToolResult("x", files=[image])) == [image]   # any picture a chat makes
    assert vc.images_to_check(chart, {"name": "generate_image"}, ToolResult("x", files=[image])) == [image]
    other, _, _ = _loop(tmp_path, request="compute the primes below 100", program=False)
    other._config.coding = True
    assert vc.images_to_check(other, script, ToolResult("x", files=[image])) == []    # coding, no picture asked
    asked, _, _ = _loop(tmp_path, request="disegnami un gatto", program=False)
    asked._config.coding = True
    assert vc.images_to_check(asked, script, ToolResult("x", files=[image])) == [image]


def test_the_image_is_shrunk_and_an_svg_is_drawn(tmp_path):
    import base64
    import io

    big = _png(tmp_path / "big.png", (10, 120, 200), (3000, 2000))
    data = asyncio.run(vc.encoded(big, 1024))
    with Image.open(io.BytesIO(base64.b64decode(data))) as image:
        assert max(image.size) == 1024
    svg = tmp_path / "m.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100">'
                   '<polygon points="0,100 100,0 200,100" fill="#fff"/></svg>', encoding="utf-8")
    assert asyncio.run(vc.encoded(svg, 512))
    (tmp_path / "broken.png").write_bytes(b"not a png")
    assert asyncio.run(vc.encoded(tmp_path / "broken.png", 512)) is None


def test_the_verdict():
    look = vc.verdict("```json\n" + _verdict(9) + "\n```", Path("a.png"))
    assert look.score == 5 and look.defects == ["white background"] and look.fix == "paint a sky gradient"
    assert vc.verdict("it looks nice", Path("a.png")) is None
    assert vc.verdict('{"score": "two"}', Path("a.png")) is None


def test_the_judge(tmp_path):
    loop, _, _ = _loop(tmp_path)
    assert asyncio.run(vc.judge(loop)) == ("m-vision", "turn")
    loop._services.ollama.gpu.generation_busy = True                      # a generation holds the GPU: no look
    assert asyncio.run(vc.judge(loop)) is None
    blind, _, _ = _loop(tmp_path, vision=False)
    assert asyncio.run(vc.judge(blind)) is None                          # no vision service

    class Residency:
        def __init__(self, fits):
            self.fits = fits

        async def is_resident(self, name):
            return False

        async def fits_alongside(self, name):
            return self.fits

    async def name():
        return "qwen3-vl:8b"
    blind._services.vision = SimpleNamespace(model_name=name)
    blind._services.residency = Residency(False)
    assert asyncio.run(vc.judge(blind)) is None                          # it would evict the chat model
    blind._services.residency = Residency(True)
    assert asyncio.run(vc.judge(blind)) == ("qwen3-vl:8b", "vision")


def test_a_low_score_asks_one_repair_and_keeps_the_first_image(tmp_path):
    first = _png(tmp_path / "mountain.png")
    loop, sent, notes = _loop(tmp_path, answers=[_verdict(2)])
    asyncio.run(vc.after_call(loop, {"name": "run_python"}, ToolResult("ok", files=[first])))
    look = sent[0]
    assert look["messages"][:-1] == loop._last_request[0]                 # the turn's request, extended
    assert look["messages"][-1]["images"] and LIVE.strip()[:40] in look["messages"][-1]["content"]
    assert look["tools"] == loop._tool_schemas() and look["think"] is False and look["format"] == vc.VERDICT_SCHEMA
    assert look["options"]["num_predict"] == 200 and look["options"]["num_ctx"] == 8192
    assert len(notes) == 1 and "2/5" in notes[0] and "white background" in notes[0] and "mountain_first.png" in notes[0]
    assert (tmp_path / "mountain_first.png").is_file() and first.is_file()
    assert vc.take_repair(loop) is True and vc.take_repair(loop) is False   # the next step thinks, once


def test_the_better_image_is_presented(tmp_path):
    first = _png(tmp_path / "mountain.png")
    loop, sent, notes = _loop(tmp_path, answers=[_verdict(2), _verdict(1), _verdict(3)])
    asyncio.run(vc.after_call(loop, {"name": "run_python"}, ToolResult("ok", files=[first])))
    _png(first, (20, 60, 160))                                            # the repair overwrote the same name
    repaired = ToolResult("ok", files=[first])
    asyncio.run(vc.after_call(loop, {"name": "run_python"}, repaired))
    assert len(sent) == 2 and "present mountain_first.png" in notes[-1]
    assert repaired.files[-1] == tmp_path / "mountain_first.png"         # attached again: the last image shown
    loop._services.settings.agent.visual_check_max_looks = 3
    third = ToolResult("ok", files=[_png(tmp_path / "again.png")])
    asyncio.run(vc.after_call(loop, {"name": "run_python"}, third))
    assert len(sent) == 3 and "repair round" not in notes[-1]             # looked at, never a second repair
    asyncio.run(vc.after_call(loop, {"name": "run_python"}, ToolResult("ok", files=[_png(tmp_path / "four.png")])))
    assert len(sent) == 3 and "could NOT be looked at" in notes[-1]       # the looks used up: said


def test_a_pass_tells_what_was_seen_and_a_slow_look_is_said(tmp_path):
    loop, sent, notes = _loop(tmp_path, answers=[_verdict(5), _verdict(5)])
    asyncio.run(vc.after_call(loop, {"name": "run_python"}, ToolResult("ok", files=[_png(tmp_path / "a.png")])))
    asyncio.run(vc.after_call(loop, {"name": "run_python"}, ToolResult("ok", files=[_png(tmp_path / "b.png")])))
    assert len(sent) == 2 and len(notes) == 2 and notes[0].startswith("[Visual check] a.png, looked at: Una montagna")
    assert "repair round" not in notes[0]                                 # a pass: what it saw, no repair
    slow, _, slow_notes = _loop(tmp_path, answers=[_verdict(1)], delay=1.0)
    slow._services.settings.agent.visual_check_timeout_s = 0.05
    asyncio.run(vc.after_call(slow, {"name": "run_python"}, ToolResult("ok", files=[_png(tmp_path / "c.png")])))
    assert slow_notes and "c.png could NOT be looked at" in slow_notes[0]  # said, never invented
    assert any("no look" in text for _, text, _ in slow._trace.events)


# --------------------------------------------------------------------------- #
# Through the real ChatRunner
# --------------------------------------------------------------------------- #

class PaintTool(Tool):
    """run_python as the check sees it: a script that paints a PNG (white first, then a scene)."""
    name = "run_python"
    visual_output, visual_repair = "any", True
    description = "Runs a Python script"
    input_schema = {"type": "object", "properties": {"code": {"type": "string"}}, "required": []}
    read_only = True

    def __init__(self, folder: Path):
        self.folder, self.runs = folder, 0

    async def run(self, arguments, context):
        self.runs += 1
        colour = (255, 255, 255) if self.runs == 1 else (90, 140, 210)
        path = _png(self.folder / f"mountain_{self.runs}.png", colour)
        return ToolResult(output=f"Exit code: 0\n--- produced files ---\n{path}", files=[path])


def _chat(services, tmp_path, scripts, verdicts, setting=True):
    services.settings.agent.visual_check = setting
    services.permissions.set_policy(PaintTool.name, "auto")
    tool = PaintTool(tmp_path)
    scripted = offline(services, scripts, [tool])
    model = ModelInfo(name=MODEL, capabilities=["tools", "vision", "thinking"], context_length=8192)

    async def get_model(name):
        return model if name == MODEL else None
    services.models.get = get_model
    looks, thinks = [], []

    async def chat(model_name, messages, tools=None, think=None, options=None, format=None, **kwargs):
        if str(messages[-1].get("content") or "").startswith("[Visual check by the system"):
            looks.append(messages)
            return {"content": verdicts.pop(0)}
        return {"content": ""}
    services.ollama.chat = chat

    def stream(model_name, messages, tools=None, think=None, options=None):
        thinks.append(think)
        return scripted(model_name, messages, tools, think, options)
    services.ollama.chat_stream = stream
    runner = ChatRunner(services)
    chat_row = services.conversations.create_conversation(model=MODEL)

    def turn(message, more=None):
        if more is not None:
            scripted.scripts = list(more)
        return asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=chat_row["id"], message=message, model=MODEL, language="it", verification="light"))))
    return turn, scripted, looks, thinks, chat_row


def test_a_garbled_picture_is_repaired_once_and_the_next_turn_has_no_look(services, tmp_path):
    scripts = [[call_chunk("run_python", {"code": "first"})], [call_chunk("run_python", {"code": "second"})],
               [final_chunk("Ecco la montagna innevata.")]]
    turn, scripted, looks, thinks, chat_row = _chat(services, tmp_path, scripts, [_verdict(2), _verdict(4)])
    events = turn(LIVE)
    assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    assert len(looks) == 2
    first_request = json.dumps(scripted.calls[0], ensure_ascii=False)
    assert json.dumps(looks[0][:-1], ensure_ascii=False) == first_request          # the look extends the request
    second, third = (json.dumps(call, ensure_ascii=False) for call in scripted.calls[1:3])
    assert "[Visual check] mountain_1.png, looked at:" in second and "mountain_1_first.png" in second
    assert "The first picture scored 2/5, the repaired one 4/5: present mountain_2.png" in third
    assert third.startswith(second[:-1])                                           # prefix-extension kept
    assert thinks[:2] == [True, True]                     # a program request thinks; the repair step thinks again
    assert (tmp_path / "mountain_1.png").is_file() and (tmp_path / "mountain_1_first.png").is_file()
    texts = [m["content"] for m in services.conversations.list_messages(chat_row["id"]) if m["role"] == "assistant"]
    assert texts[-1] == "Ecco la montagna innevata."
    calls_before = len(scripted.calls)
    turn("grazie, è bellissima", [[final_chunk("Prego!")]])
    assert len(looks) == 2 and thinks[calls_before:] == [False]                    # an ordinary turn: as before


def test_the_switch_off_never_looks(services, tmp_path):
    scripts = [[call_chunk("run_python", {"code": "first"})], [final_chunk("Ecco.")]]
    turn, scripted, looks, _, _ = _chat(services, tmp_path, scripts, [_verdict(1)], setting=False)
    turn(LIVE)
    assert looks == [] and "[Visual check]" not in json.dumps(scripted.calls, ensure_ascii=False)
