"""
AR-14: the stream event registry (engine/core/stream_event_types.py).

  - the docstring of engine/core/stream_events.py lists exactly the registered types;
  - every type the engine can emit (a static scan of engine/ for StreamEvent(...) and the steering worker's kinds,
    plus the events of real chat turns) is registered, and every registered type is emitted somewhere;
  - each type round-trips through to_sse / from_sse and its example validates against the exported JSON schema;
  - each chat-stream type is replayed to a reconnecting client as its replay rule says (TurnBroadcast);
  - docs/stream_events.schema.json is up to date;
  - no run-time validation: the emitting path never imports the registry;
  - every client ignores an event type it does not know (python-client, CLI at run time; web, VS Code, browser
    extension and JetBrains by their dispatch's default branch).
"""

from __future__ import annotations

import asyncio
import io
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core import stream_event_types as registry
from engine.core import stream_events
from engine.core.stream_events import StreamEvent, from_sse

ROOT = Path(__file__).resolve().parents[3]
ENGINE = ROOT / "engine"
UNKNOWN = {"type": "an_event_from_the_future", "text": "never shown", "payload": {"x": 1}}
# StreamEvent(...) built from a variable that is already a registered event's type (text runs, merged text)
DYNAMIC_SITES = {"engine/agents/runs/turn_broadcast.py", "engine/core/stream_events.py"}


def docstring_types() -> set[str]:
    return set(re.findall(r"(?m)^    ([a-z_]+) +\S", stream_events.__doc__ or ""))


def emitted_types() -> dict[str, set[str]]:
    """type -> files emitting it, from the source of engine/."""
    found: dict[str, set[str]] = {}
    unresolved: list[str] = []
    for path in ENGINE.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "StreamEvent(" not in text:
            continue
        name = str(path.relative_to(ROOT))
        constants = dict(re.findall(r'(?m)^([A-Z_]+) = "([a-z_]+)"', text))
        for match in re.finditer(r"StreamEvent\(\s*([^,)]+)", text):
            argument = match.group(1).strip()
            literals = re.findall(r'"([a-z_]+)"', argument)
            if literals and argument.startswith('"'):
                for literal in literals:                          # "complete" if kind == "done" else kind
                    if literal != "done" or argument == '"done"':
                        found.setdefault(literal, set()).add(name)
            elif argument in constants:
                found.setdefault(constants[argument], set()).add(name)
            elif name not in DYNAMIC_SITES and not argument.startswith(("type", "self", "cls")):
                unresolved.append(f"{name}: StreamEvent({argument}")
    assert not unresolved, f"event types the scan cannot resolve: {unresolved}"
    worker = (ENGINE / "llm" / "activation_steering" / "worker.py").read_text(encoding="utf-8")
    for kind in re.findall(r'write\(\{"type": "([a-z_]+)"', worker):      # relayed by the steering lab route
        found.setdefault("complete" if kind == "done" else kind, set()).add("engine/llm/activation_steering/worker.py")
    return found


def test_the_docstring_lists_exactly_the_registered_types():
    assert docstring_types() == set(registry.EVENTS)


def test_every_emitted_type_is_registered_and_every_registered_type_is_emitted():
    emitted = emitted_types()
    unregistered = {kind: sorted(files) for kind, files in emitted.items() if kind not in registry.EVENTS}
    assert not unregistered, f"register these event types in engine/core/stream_event_types.py: {unregistered}"
    assert set(registry.EVENTS) - set(emitted) == set(), "registered but never emitted"


def test_every_spec_is_well_formed():
    for name, spec in registry.EVENTS.items():
        assert spec.replay in registry.REPLAY_RULES, name
        assert spec.streams and set(spec.streams) <= set(registry.STREAMS), name
        assert spec.summary, name
        if spec.replay not in (registry.NONE,):
            assert "chat" in spec.streams, f"{name}: a replay rule applies to the chat stream only"


@pytest.mark.parametrize("name", sorted(registry.EVENTS))
def test_round_trip_and_schema(name):
    jsonschema = pytest.importorskip("jsonschema")
    spec = registry.EVENTS[name]
    event = StreamEvent(name, dict(spec.example))
    parsed = from_sse(event.to_sse())
    assert parsed == {"type": name, **spec.example}
    schema = registry.json_schema()
    jsonschema.validate(parsed, {**schema["$defs"][name], "$schema": schema["$schema"]})
    jsonschema.validate(parsed, schema)
    if name in ("token", "thinking"):
        bad = {"type": name, "text": 3}
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(bad, schema["$defs"][name])


def test_the_exported_schema_is_up_to_date():
    assert registry.SCHEMA_PATH.read_text(encoding="utf-8") == registry.schema_text(), \
        "python -m engine.core.stream_event_types --write"
    assert registry.main(["--check"]) == 0


def test_no_validation_on_the_emitting_path():
    for path in (ENGINE / "core" / "stream_events.py", ENGINE / "agents" / "runs" / "turn_broadcast.py",
                 ENGINE / "agents" / "chat" / "streaming.py", ENGINE / "agents" / "loop" / "agent_loop.py"):
        imports = re.findall(r"(?m)^\s*(?:from|import) .*$", path.read_text(encoding="utf-8"))
        assert not [line for line in imports if "stream_event_types" in line], path


# ---------------------------------------------------------------------------- replay per type


def _replay_of(events: list[StreamEvent], live: list[StreamEvent] = ()) -> list[StreamEvent]:
    from engine.agents.runs.turn_broadcast import TurnBroadcast

    async def run():
        broadcast = TurnBroadcast("c1", None, coalesce_seconds=0)
        for event in events:
            await broadcast.emit(event)
        for event in live:
            if event.type == "activity":
                broadcast._send_activity(event)
            else:
                broadcast._send_live(event)
        queue = broadcast.subscribe(replay=True)
        replayed = []
        while not queue.empty():
            item = queue.get_nowait()
            if item is not None:
                replayed.append(item)
        broadcast.finish()
        return replayed

    return asyncio.run(run())


CHAT_TYPES = sorted(name for name, spec in registry.EVENTS.items() if spec.replay != registry.NONE)


@pytest.mark.parametrize("name", CHAT_TYPES)
def test_replay_follows_the_rule(name):
    spec = registry.EVENTS[name]
    event = StreamEvent(name, dict(spec.example))
    if spec.replay == registry.LIVE:
        replayed = _replay_of([], live=[event])
        expected_present = name == "activity"          # the agents list is replayed only while agents are running
    elif spec.replay == registry.GENERATED:
        replayed = _replay_of([StreamEvent("token", {"text": "x"})])
        assert replayed[0].type == "resume"            # every replay starts with one
        return
    elif spec.replay == registry.RESOLVED:
        request = StreamEvent("permission_request", dict(registry.EVENTS["permission_request"].example))
        resolved = StreamEvent("permission_resolved", dict(registry.EVENTS["permission_resolved"].example))
        open_replay = _replay_of([request])
        assert [e.type for e in open_replay].count("permission_request") == 1   # an open request is replayed
        replayed = _replay_of([request, resolved])
        expected_present = False
    elif spec.replay == registry.LAST:
        replayed = _replay_of([StreamEvent(name, {"text": "first"}), event])
        assert [e.data for e in replayed if e.type == name] == [spec.example]
        return
    else:
        replayed = _replay_of([event])
        expected_present = spec.replay == registry.KEPT
    present = [e for e in replayed if e.type == name]
    assert bool(present) == expected_present, (name, [e.type for e in replayed])
    if expected_present:
        assert present[0].data == spec.example


def test_real_chat_turns_emit_only_registered_types(services, tmp_path, monkeypatch):
    from tests.unit.agents.chat import test_turn_characterisation as turns

    monkeypatch.chdir(tmp_path)
    seen: set[str] = set()
    original = turns.reduce

    def record(events):
        seen.update(event["type"] for event in events)
        return original(events)

    monkeypatch.setattr(turns, "reduce", record)
    for scenario in (turns.scenario_normal, turns.scenario_stop, turns.scenario_reconnect, turns.scenario_error,
                     turns.scenario_delegation):
        scenario(services)
    assert {"conversation", "token", "tool_call", "tool_result", "done", "resume", "error"} <= seen
    assert seen <= set(registry.EVENTS), seen - set(registry.EVENTS)


# ---------------------------------------------------------------------------- clients ignore unknown events


def test_python_client_ignores_an_unknown_event(monkeypatch):
    import sys

    sys.path.insert(0, str(ROOT / "integrations" / "python-client"))
    try:
        from carlegid_client.client import CarlEgidClient
    finally:
        sys.path.pop(0)
    client = CarlEgidClient("http://127.0.0.1:9")
    events = [{"type": "conversation", "conversation": {"id": "c1"}}, {"type": "message_start"}, UNKNOWN,
              {"type": "token", "text": "Hi"}, dict(UNKNOWN), {"type": "done"}]
    monkeypatch.setattr(client, "stream", lambda path, body: iter([dict(e) for e in events]))
    answer = client.ask("hello")
    assert answer.text == "Hi" and answer.conversation_id == "c1" and not answer.error
    assert len(answer.events) == len(events)


def test_cli_ignores_an_unknown_event():
    import sys

    sys.path.insert(0, str(ROOT / "integrations" / "cli"))
    try:
        from carlegid_cli import turn
    finally:
        sys.path.pop(0)
    out, err = io.StringIO(), io.StringIO()
    result = turn.TurnResult()
    printer = turn.TurnPrinter(SimpleNamespace(), turn.TurnOptions(), out, err, result)
    printer.handle({"type": "token", "text": "Hi"})
    printer.handle(dict(UNKNOWN))
    printer.handle({"type": "done"})
    assert result.text == "Hi" and result.error is None
    assert "never shown" not in out.getvalue() + err.getvalue()


JS_DISPATCH = [ROOT / "interface" / "js" / "chat_events.js",
               ROOT / "integrations" / "vscode-carlegid" / "media" / "chat.js",
               ROOT / "integrations" / "browser-carlegid" / "panel.js"]


@pytest.mark.parametrize("path", JS_DISPATCH, ids=lambda p: str(p.relative_to(ROOT)))
def test_js_clients_ignore_an_unknown_event(path):
    """The switch on the event type that handles "token" ends with a default branch that only breaks."""
    text = path.read_text(encoding="utf-8")
    start = text.index('case "token":')
    default = text.index("default:", start)
    branch = text[default + len("default:"):text.index("}", default)]
    code = re.sub(r"//[^\n]*", "", branch).split()
    assert code in (["break;"], ["return;"]), f"{path}: default branch {branch!r}"
    assert "throw" not in text[start:default]


def test_jetbrains_ignores_an_unknown_event():
    path = ROOT / "integrations" / "jetbrains-carlegid" / "src" / "main" / "kotlin" / "dev" / "carlegid" / "jetbrains" \
        / "toolwindow" / "SwingChatPanel.kt"
    text = path.read_text(encoding="utf-8")
    start = text.index('"token" ->')
    fallback = text.index("else ->", start)
    assert text[fallback:].split("\n", 1)[0].strip() == "else -> return"
