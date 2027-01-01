"""
Characterisation of ChatRunner._run_turn (AR-12): what a turn emits and sends, recorded BEFORE the turn was split
into phases (engine/agents/chat/turn_phases/) and asserted unchanged after.

Each scenario runs the real ChatRunner with a scripted model (no Ollama, no network) and is reduced to a golden list
of (event type, key fields) plus a digest of every system prompt the model received (ids, dates and times
normalised): a normal turn, a second turn in the same chat (its stable prompt prefix byte-identical to the first's),
stop mid-stream, regenerate, resume after a reconnection, the error path, a delegation turn, a coding turn on a
project.

The golden file is tests/fixtures/chat/turn_golden.json; after a deliberate behaviour change:
    python tests/unit/agents/chat/test_turn_characterisation.py --record
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.llm.catalogue.model_registry import ModelInfo

MODEL = "m-golden"
GOLDEN = Path(__file__).resolve().parents[3] / "fixtures" / "chat" / "turn_golden.json"
# Events whose number depends on timing (heartbeats, the live sub-agent list): left out of the golden lists
TIMING_EVENTS = {"activity", "agents"}
VOLATILE = [
    # the machine (kernel release, desktop session, user, home): the goldens broke when the kernel went from
    # 7.0.0-42 to 7.0.0-43 (2026-11-15: every scenario passes again with the old release string)
    (re.compile(r"- System: [^\n\\]*"), "- System: <machine>"),
    (re.compile(r"time zone \S+ \(UTC[+-]\d{2}:\d{2}\)"), "time zone <zone>"),    # the digests changed with DST
    (re.compile(r"ISO week \d+, day \d+"), "ISO week <n>"),
    (re.compile(r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\b"),
     "<month>"),
    (re.compile(r"\b(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\b"), "<day>"),
    (re.compile(r"- Calendar \(.*?(?=\\n|$)", re.M), "- Calendar <week>"),    # the week from today, day by day
    (re.compile(r"\b[0-9a-f]{32}\b|\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"), "<id>"),
    (re.compile(r"(workspace/)[0-9a-f]{6,31}\b"), r"\1<id>"),    # a cut chat folder in a tool error note
    (re.compile(r"\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?([+-]\d{2}:?\d{2}|Z)?)?"), "<date>"),
    (re.compile(r"\b\d{1,2}:\d{2}(:\d{2})?\b"), "<time>"),
    (re.compile(r"\b\d{1,2}/\d{1,2}/\d{4}\b"), "<date>"),
    (re.compile(r"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b"), "<day>"),
    (re.compile(r"\b\d{1,2} (?=(January|February|March|April|May|June|July|August|September|October|November|"
                r"December)\b)"), ""),
    (re.compile(r"\((early morning|morning|lunchtime|afternoon|evening|night|late night|midday|noon)\)"), "(<part>)"),
    (re.compile(r"time zone \S+ \(UTC[^)]*\)"), "time zone <zone>"),
    (re.compile(r"ISO week \d+, day \d+ of the year"), "ISO week <week>"),
    (re.compile(r"\b(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\b"), "<day>"),
    (re.compile(r"\b(January|February|March|April|May|June|July|August|September|October|November|December)"
                r"( \d{1,2})?(,? \d{4})?\b"), "<month>"),
    (re.compile(r"(/tmp|/dev/shm|/private/var|[A-Z]:\\)[^\s\"']*"), "<path>"),
    # the day of the month left before a month already replaced ("<day> 6 <month> 2026"): the golden changed every day
    (re.compile(r"\b\d{1,2} <month>( \d{4})?"), "<date>"),
    (re.compile(r"\bG:\d{3}\.\d{4}\b"), "<version>"),   # CarlEgid's version, raised with every change (config/VERSION)
]


def normalised(text: str) -> str:
    for pattern, replacement in VOLATILE:
        text = pattern.sub(replacement, text)
    return text


def digest(text: str) -> str:
    return hashlib.sha256(normalised(text).encode("utf-8")).hexdigest()[:16]


# --------------------------------------------------------------------------- #
# Scripted model and offline services
# --------------------------------------------------------------------------- #

class ScriptedModel:
    """chat_stream / chat of a fake backend: each streamed request plays the next script and is recorded."""

    def __init__(self, scripts):
        self.scripts = list(scripts)
        self.requests: list[dict] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        self.requests.append({"messages": json.loads(json.dumps(messages, default=str)),
                              "tools": sorted(t["function"]["name"] for t in tools or [])})
        script = self.scripts.pop(0) if self.scripts else [{"message": {"content": "Done."}, "done": True}]

        async def stream():
            for chunk in script:
                if isinstance(chunk, Exception):
                    raise chunk
                if callable(chunk):
                    await chunk()
                else:
                    yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        return {"content": '{"ok": true, "problems": []}'}


def offline(services, scripts, tools=("read_file",)) -> ScriptedModel:
    info = ModelInfo(name=MODEL, capabilities=["tools"], context_length=16384, parameter_size="8.0B")
    scripted = ScriptedModel(scripts)

    async def get_model(name):
        return info if name == MODEL else None

    async def models(*args, **kwargs):
        return [info]

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 16384}

    async def select(*args, **kwargs):
        return [tool for tool in (services.tools.get(name) for name in tools) if tool is not None]

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    async def allow(*args, **kwargs):
        return True

    services.models.get = get_model
    services.models.list_models = models
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.settings.agent.python_executable = sys.executable
    services.recall = None
    services.skills = None
    services.ollama.chat_stream = scripted.chat_stream
    services.ollama.chat = scripted.chat
    services.ollama.embed = nothing
    services.permissions.request = allow
    return scripted


def text(content: str, done: bool = True) -> dict:
    return {"message": {"content": content}, "done": done, **({"done_reason": "stop"} if done else {})}


def tool_call(name: str, arguments: dict) -> dict:
    return {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]},
            "done": True}


# --------------------------------------------------------------------------- #
# Reduction to (type, key fields)
# --------------------------------------------------------------------------- #

def key_fields(event: dict) -> list:
    kind = event["type"]
    if kind in ("token", "thinking"):
        return [kind, normalised(event.get("text", ""))]
    if kind in ("status", "error"):
        return [kind, normalised(str(event.get("text", "")))]
    if kind == "title":
        return [kind, event.get("title")]
    if kind == "tool_call":
        return [kind, event.get("name"), json.loads(normalised(json.dumps(event.get("arguments"), sort_keys=True)))]
    if kind == "tool_result":
        return [kind, event.get("name"), bool(event.get("ok"))]
    if kind == "message_start":
        return [kind, event.get("model")]
    if kind == "message_end":
        message = event.get("message") or {}
        return [kind, message.get("role"), normalised(str(message.get("content") or ""))]
    if kind == "history":
        return [kind, len(event.get("messages") or []), bool(event.get("partial"))]
    if kind == "attachment":
        attached = event.get("file") or event.get("attachment") or {}
        return [kind, attached.get("kind") or attached.get("type") or ""]
    return [kind]


def reduce(events: list[dict]) -> list[list]:
    reduced: list[list] = []
    for event in events:
        if event["type"] in TIMING_EVENTS:
            continue
        fields = key_fields(event)
        if fields[0] in ("token", "thinking") and reduced and reduced[-1][0] == fields[0]:
            reduced[-1] = [fields[0], reduced[-1][1] + fields[1]]       # coalescing depends on timing: merged
            continue
        reduced.append(fields)
    return reduced


def system_prompts(model: ScriptedModel, start: int = 0) -> list[str]:
    return [request["messages"][0]["content"] for request in model.requests[start:]
            if request["messages"] and request["messages"][0].get("role") == "system"]


def sent(model: ScriptedModel) -> list[str]:
    """Digest of every whole request (all messages + tool names): the turn note and the history too."""
    return [digest(json.dumps(request, ensure_ascii=False, sort_keys=True)) for request in model.requests]


def stable_prefix(prompt: str) -> str:
    """The cached part of the system prompt (everything before the turn note, when there is one)."""
    return prompt.split("\n\n# Turn note", 1)[0]


async def drain(stream) -> list[dict]:
    events = []
    async for sse in stream:
        events.append(json.loads(sse[6:]))
    return events


async def read_until(stream, event_type: str) -> list[dict]:
    events = []
    while True:
        event = json.loads((await stream.__anext__())[6:])
        events.append(event)
        if event["type"] == event_type:
            return events


def request(conversation_id=None, message="Read notes.txt and summarise it", **extra):
    from engine.agents.chat.runner import ChatTurnRequest

    return ChatTurnRequest(conversation_id=conversation_id, message=message, **{"model": MODEL, "language": "en", **extra})


# --------------------------------------------------------------------------- #
# Scenarios: each returns {"events": [...], "prompts": [...]} (plus scenario-specific facts)
# --------------------------------------------------------------------------- #

def scenario_normal(services) -> dict:
    from engine.agents.chat.runner import ChatRunner

    model = offline(services, [[tool_call("read_file", {"path": "notes.txt"})], [text("It says hello.")]])
    runner = ChatRunner(services)
    events = asyncio.run(drain(runner.stream_turn(request(effort="fast"))))
    return {"events": reduce(events), "prompts": [digest(p) for p in system_prompts(model)], "sent": sent(model),
            "tools": model.requests[0]["tools"]}


def scenario_multi_turn(services) -> dict:
    from engine.agents.chat.runner import ChatRunner

    model = offline(services, [[text("Hello! How can I help?")], [text("Paris is the capital of France.")]])
    runner = ChatRunner(services)

    async def run():
        first = await drain(runner.stream_turn(request(message="Hi there")))
        cid = first[0]["conversation"]["id"]
        second = await drain(runner.stream_turn(request(cid, message="What is the capital of France?")))
        return first, second

    first, second = asyncio.run(run())
    prompts = system_prompts(model)
    return {"events": [reduce(first), reduce(second)], "prompts": [digest(p) for p in prompts], "sent": sent(model),
            "same_stable_prefix": stable_prefix(prompts[0]) == stable_prefix(prompts[-1]),
            "messages_sent": [len(r["messages"]) for r in model.requests]}


def scenario_stop(services) -> dict:
    from engine.agents.chat.runner import ChatRunner

    async def never():
        await asyncio.Event().wait()

    model = offline(services, [[text("Working on ", done=False), never]])
    runner = ChatRunner(services)

    async def run():
        stream = runner.stream_turn(request(effort="fast"))
        events = await read_until(stream, "token")
        cid = events[0]["conversation"]["id"]
        runner.stop(cid)
        events += await drain(stream)
        await asyncio.sleep(0)
        return events, cid

    events, cid = asyncio.run(run())
    saved = services.conversations.list_messages(cid)
    return {"events": reduce(events), "prompts": [digest(p) for p in system_prompts(model)], "sent": sent(model),
            "saved": [[m["role"], normalised(m["content"] or "")] for m in saved]}


def scenario_regenerate(services) -> dict:
    from engine.agents.chat.runner import ChatRunner

    model = offline(services, [[text("First answer.")], [text("Second answer.")]])
    runner = ChatRunner(services)

    async def run():
        first = await drain(runner.stream_turn(request(message="Tell me a fact", effort="fast")))
        cid = first[0]["conversation"]["id"]
        again = await drain(runner.stream_turn(request(cid, message="", regenerate=True, effort="fast")))
        return again, cid

    events, cid = asyncio.run(run())
    saved = services.conversations.list_messages(cid)
    return {"events": reduce(events), "prompts": [digest(p) for p in system_prompts(model)], "sent": sent(model),
            "saved": [[m["role"], normalised(m["content"] or "")] for m in saved]}


def scenario_reconnect(services) -> dict:
    from engine.agents.chat.runner import ChatRunner

    gate = {}

    async def wait_gate():
        await gate["open"].wait()

    model = offline(services, [[text("Partial ", done=False), wait_gate, text("answer.")]])
    runner = ChatRunner(services)

    async def run():
        gate["open"] = asyncio.Event()
        stream = runner.stream_turn(request(effort="fast"))
        first = await read_until(stream, "token")
        cid = first[0]["conversation"]["id"]
        await stream.aclose()                                   # the client disconnects; the turn goes on
        resumed = runner.resume_stream(cid)
        replay = await read_until(resumed, "token")
        gate["open"].set()
        replay += await drain(resumed)
        return replay

    events = asyncio.run(run())
    return {"events": reduce(events), "prompts": [digest(p) for p in system_prompts(model)], "sent": sent(model)}


def scenario_error(services) -> dict:
    from engine.agents.chat.runner import ChatRunner

    model = offline(services, [[RuntimeError("backend exploded")]])
    runner = ChatRunner(services)
    events = asyncio.run(drain(runner.stream_turn(request(effort="fast"))))
    return {"events": reduce(events), "prompts": [digest(p) for p in system_prompts(model)], "sent": sent(model)}


def scenario_missing_model(services) -> dict:
    from engine.agents.chat.runner import ChatRunner

    offline(services, [])
    runner = ChatRunner(services)
    events = asyncio.run(drain(runner.stream_turn(request(model="not-installed"))))
    return {"events": reduce(events)}


def scenario_delegation(services) -> dict:
    from engine.agents.chat.runner import ChatRunner

    model = offline(services, [[tool_call("delegate_task", {"agent": "researcher", "task": "Find what notes.txt says"})],
                               [text("The researcher found: hello.")], [text("It says hello.")]],
                    tools=("read_file", "delegate_task"))
    runner = ChatRunner(services)
    events = asyncio.run(drain(runner.stream_turn(request(message="Ask the researcher what notes.txt says"))))
    return {"events": reduce(events), "prompts": [digest(p) for p in system_prompts(model)], "sent": sent(model),
            "requests": len(model.requests)}


def scenario_coding(services, folder: Path) -> dict:
    from engine.agents.chat.runner import ChatRunner

    project = folder / "proj"
    (project / "pkg").mkdir(parents=True)
    (project / "CarlEgid.md").write_text("# Project\n\n- Run the tests with pytest.\n", encoding="utf-8")
    (project / "pkg" / "__init__.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    model = offline(services, [[tool_call("read_file", {"path": "pkg/__init__.py"})],
                               [text("The bug is in add: it subtracts.")]],
                    tools=("read_file", "search_code", "edit_file"))
    runner = ChatRunner(services)
    cid = services.conversations.create_conversation(model=MODEL)["id"]
    services.conversations.update_conversation(cid, code_folder=str(project))
    events = asyncio.run(drain(runner.stream_turn(request(cid, message="Fix the bug in the add function of pkg",
                                                          effort="fast"))))
    return {"events": reduce(events), "prompts": [digest(p) for p in system_prompts(model)], "sent": sent(model),
            "tools": model.requests[0]["tools"] if model.requests else []}


SCENARIOS = {
    "normal": scenario_normal, "multi_turn": scenario_multi_turn, "stop": scenario_stop,
    "regenerate": scenario_regenerate, "reconnect": scenario_reconnect, "error": scenario_error,
    "missing_model": scenario_missing_model, "delegation": scenario_delegation,
}


def run_scenario(name: str, services, folder: Path) -> dict:
    if name == "coding":
        return scenario_coding(services, folder)
    return SCENARIOS[name](services)


ALL = [*SCENARIOS, "coding"]


RECORD = os.environ.get("CARLEGID_RECORD_TURN_GOLDEN") == "1"


@pytest.mark.parametrize("name", ALL)
def test_turn_matches_the_recorded_golden(name, services, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = json.loads(json.dumps(run_scenario(name, services, tmp_path)))
    golden = json.loads(GOLDEN.read_text(encoding="utf-8")) if GOLDEN.exists() else {}
    if RECORD:
        golden[name] = result
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(json.dumps(golden, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        return
    assert result == golden[name]


def test_second_turn_keeps_the_stable_prompt_prefix(services, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert scenario_multi_turn(services)["same_stable_prefix"] is True


if __name__ == "__main__" and "--record" in sys.argv:
    import subprocess

    raise SystemExit(subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", __file__,
                                     "-k", "matches"], env={**os.environ, "CARLEGID_RECORD_TURN_GOLDEN": "1"},
                                    check=False).returncode)
