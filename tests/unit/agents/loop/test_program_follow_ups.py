"""
The live retry of 2026-11-25 15:20 (a CarlEgid chat, qwen3.5-uncensored:9b), reproduced through the real ChatRunner
with a scripted model that has vision and thinking, a fake run_python that writes into the chat's outputs/ (failing
twice first, as the live one did on an RGBA colour) and the real show_to_user:

  turn 1  "voglio un immagine di una montagna innevata falla in python": the model answers with a plan and a script
          in a code block, nothing run -> withdrawn once, the next step runs the script (program_run.py);
  turn 2  "eseguilo e fammi vedere": a follow-up of the program task (program_task.py): thinking on at its first step;
  turn 3  "mostrami il file png creato": two failed runs, then the image at a later step: thinking on after each
          failure, the visual check LOOKS at the image against the task's request (it never fired live: the message
          named neither a picture nor a program), show_to_user takes the item's "image" key as its url.
An ordinary chat with the same third message: thinking off, no look, no push.
"""

from __future__ import annotations

import asyncio
import json

from PIL import Image

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.llm.catalogue.model_registry import ModelInfo
from engine.tools.framework.base import Tool, ToolResult
from tests.support.reliability_chat import MODEL, call_chunk, drain, final_chunk, offline

ORIGIN = "voglio un immagine di una montagna innevata falla in python"
PLAN = ("Per creare l'immagine userò la libreria PIL. Ecco lo script:\n\n```python\nfrom PIL import Image\n"
        "Image.new('RGB', (1024, 768), 'skyblue').save('outputs/montagna_innevata.png')\n```")
RGBA_ERROR = "Exit code: 1\n--- output ---\nTypeError: ImageDraw.ellipse() got an unexpected keyword argument 'alpha'"


class ScriptTool(Tool):
    """run_python as the live turn saw it: failures first (results[i] False), then the PNG in the chat's outputs/."""
    name = "run_python"
    visual_output, visual_repair = "any", True        # as RunPythonTool declares (loop/visual_kinds.py)
    description = "Runs a Python script"
    input_schema = {"type": "object", "properties": {"code": {"type": "string"}}, "required": []}
    read_only = True

    def __init__(self, results):
        self.results, self.runs = list(results), 0

    async def run(self, arguments, context):
        ok = self.results.pop(0) if self.results else True
        self.runs += 1
        if not ok:
            return ToolResult(RGBA_ERROR, ok=False)
        path = context.workspace / "outputs" / "montagna_innevata.png"
        Image.new("RGB", (64, 48), (90, 140, 210)).save(path)
        return ToolResult(f"Exit code: 0\n--- produced files ---\n{path}", files=[path])


def _chat(services, results):
    services.permissions.set_policy(ScriptTool.name, "auto")
    script = ScriptTool(results)
    scripted = offline(services, [], [script, services.tools.get("show_to_user")])
    model = ModelInfo(name=MODEL, capabilities=["tools", "vision", "thinking"], context_length=8192)

    async def get_model(name):
        return model if name == MODEL else None
    services.models.get = get_model
    looks, thinks = [], []

    async def chat(model_name, messages, tools=None, think=None, options=None, format=None, **kwargs):
        if str(messages[-1].get("content") or "").startswith("[Visual check by the system"):
            looks.append(messages[-1]["content"])
            return {"content": json.dumps({"score": 5, "shows_request": True, "defects": [], "fix": ""})}
        return {"content": ""}
    services.ollama.chat = chat

    def stream(model_name, messages, tools=None, think=None, options=None):
        thinks.append(think)
        return scripted(model_name, messages, tools, think, options)
    services.ollama.chat_stream = stream
    runner = ChatRunner(services)
    row = services.conversations.create_conversation(model=MODEL)

    def turn(message, scripts):
        scripted.scripts = list(scripts)
        start, think_start = len(scripted.calls), len(thinks)
        events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=row["id"], message=message, model=MODEL, language="it", verification="light"))))
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
        return scripted.calls[start:], thinks[think_start:], events
    return turn, script, looks, row


def _tool_outputs(services, row):
    return [m["content"] for m in services.conversations.list_messages(row["id"]) if m["role"] == "tool"]


def test_the_live_retry_now_runs_thinks_looks_and_shows(services):
    turn, script, looks, row = _chat(services, [True, True, False, False, True])
    calls, thinks, _ = turn(ORIGIN, [[final_chunk(PLAN)], [call_chunk("run_python", {"code": "x"})],
                                     [final_chunk("Ecco la montagna.")]])
    assert script.runs == 1                                                    # the push: the script really ran
    assert "no program ran in this turn" in json.dumps(calls[1], ensure_ascii=False)
    assert thinks[0] is True                                                   # a program request thinks
    calls, thinks, _ = turn("eseguilo e fammi vedere", [[call_chunk("run_python", {"code": "x"})],
                                                       [final_chunk("Fatto.")]])
    assert thinks[0] is True and script.runs == 2                              # a follow-up of the task
    looks_before = len(looks)
    image = "outputs/montagna_innevata.png"
    item = {"caption": "Montagna innevata", "description": "PNG", "image": image}
    calls, thinks, events = turn("mostrami il file png creato", [
        [call_chunk("run_python", {"code": "x"})], [call_chunk("run_python", {"code": "y"})],
        [call_chunk("run_python", {"code": "z"})],
        [call_chunk("show_to_user", {"kind": "images", "title": "Montagna", "items": [item]})],
        [final_chunk("Ecco l'immagine.")]])
    assert thinks[:3] == [True, True, True]               # the first step, then after each failed run
    assert len(looks) == looks_before + 1 and ORIGIN in looks[-1]               # looked at, against the task
    assert _tool_outputs(services, row)[-1].startswith("Shown to the user")
    assert any(e["type"] == "preview" for e in events)


def test_an_ordinary_chat_keeps_the_old_turn(services):
    turn, script, looks, _ = _chat(services, [True])
    _, thinks, _ = turn("ciao, come stai?", [[final_chunk("Bene, grazie.")]])
    assert thinks == [False]
    calls, thinks, _ = turn("mostrami il file png creato", [[call_chunk("run_python", {"code": "x"})],
                                                             [final_chunk("Ecco.")]])
    assert thinks == [False, False] and len(looks) == 1   # no program task, but any picture made is looked at
    assert "no program ran" not in json.dumps(calls, ensure_ascii=False)


def test_a_question_back_or_a_how_to_question_is_not_pushed(services):
    turn, script, _, _ = _chat(services, [])
    calls, _, _ = turn(ORIGIN, [[final_chunk("Preferisci uno stile realistico o cartone animato?")]])
    assert len(calls) == 1 and script.runs == 0
    calls, _, _ = turn("come si fa un ciclo for in python?", [[final_chunk("Così: `for x in lista:`.")]])
    assert len(calls) == 1 and script.runs == 0


def test_the_push_is_off_with_its_switch(services):
    services.settings.agent.program_request_run_push = False
    turn, script, _, _ = _chat(services, [])
    calls, _, _ = turn(ORIGIN, [[final_chunk(PLAN)]])
    assert len(calls) == 1 and script.runs == 0
