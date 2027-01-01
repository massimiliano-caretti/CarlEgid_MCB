"""
Prefix-cache stability of whole agentic CODING turns through the real ChatRunner / AgentLoop, tool-call parse
error recovery, and the context budget of the steps.

A fake model records every request. In a realistic debugging turn on an open project (CarlEgid.md + a subfolder
CarlEgid.md + tests, verification "standard", hints on, requirements extracted by the model, environment note,
initial analysis, folder-instruction / debugging / verification notes) every step request must be the previous
step request plus new messages, byte for byte, with the same system prompt and the same tool definitions; the
requirements question and the initial analysis share that prefix too. A second turn extends the first.
The only allowed exceptions are the block trims of the context builder (mid-turn compaction): they are rare and
asserted separately with a small context.

Tool-call parse errors of the backend (Ollama "XML syntax error ... element <function> closed by </parameter>")
are retried with a note, then with tools described as text, then the step ends with a notice: the turn is never
lost and its final checks still run. These tests run with agent.text_tools_after_parse_errors = 0 (every step retried
natively, the behaviour before the switch); the switch to text tools for the rest of the turn is tested in
tests/unit/agents/loop/test_text_tools_switch.py.
"""

from __future__ import annotations

import asyncio
import copy
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.loop import agent_loop as al
from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.backends.ollama_client import OllamaError

MODEL = "coder-test"
MAIN_SYSTEM_START = ("You are CarlEgid, a personal assistant", "You are CarlEgid, an autonomous coding AGENT")   # chat / coding
PARSE_ERROR = "XML syntax error on line 3: element <function> closed by </parameter>"

REQUEST = ("tests/test_slug.py::test_accented_titles fails: slugify drops the accented letters instead of "
           "transliterating them. Fix the bug in slugkit so that accented titles become plain ASCII slugs, keep the "
           "existing behaviour for plain titles, and do not rename the public functions because other modules "
           "import them. The slugs are used in public URLs, so they must stay lowercase, use single dashes between "
           "words and never start or end with a dash; the behaviour for titles made only of punctuation must not "
           "change either.")
REQUIREMENTS = ("1. Accented titles become plain ASCII slugs (test_accented_titles passes)\n"
                "2. Plain titles keep the existing behaviour\n"
                "3. Do not rename the public functions of slugkit")
ANALYSIS = ("1. Goal: accented titles must become ASCII slugs.\n2. Read slugkit/__init__.py.\n"
            "3. Hypothesis: the regex drops the non-ASCII letters.\n4. Plan: transliterate first.\n5. Run the tests.")

SLUGKIT = '''"""Slugs for titles."""
import re

_SEPARATORS = re.compile(r"[^a-z0-9]+")


def slugify(title: str) -> str:
    """Lowercase slug: words joined by dashes."""
    return _SEPARATORS.sub("-", title.lower()).strip("-")
'''
TESTS = '''from slugkit import slugify


def test_basic():
    assert slugify("Hello World") == "hello-world"


def test_accented_titles():
    assert slugify("Cafe Creme") == "cafe-creme"
    assert slugify("Caf\\u00e9 Cr\\u00e8me") == "cafe-creme"
'''
FIX_OLD = '    return _SEPARATORS.sub("-", title.lower()).strip("-")'
FIX_NEW = ('    import unicodedata\n'
           '    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii")\n'
           '    return _SEPARATORS.sub("-", ascii_title.lower()).strip("-")')


# --------------------------------------------------------------------------- #
# Fake model
# --------------------------------------------------------------------------- #

def text_chunk(text):
    return [{"message": {"content": text}, "done": True, "done_reason": "stop", "prompt_eval_count": 100,
             "eval_count": 10}]


def call_chunk(name, arguments, content=""):
    return [{"message": {"content": content, "tool_calls": [{"function": {"name": name, "arguments": arguments}}]},
             "done": True, "done_reason": "stop", "prompt_eval_count": 100, "eval_count": 10}]


def error_chunk(text=PARSE_ERROR):
    return [OllamaError(text)]


class RecordingModel:
    """
    chat_stream / chat of a fake backend. Every request is recorded with its kind:
      step      main agent step (system prompt of the orchestrator, not the analysis request)
      analysis  initial analysis of the turn
      side      non-streamed question (requirements, verifiers)
      other     any other agent (reviewer, explorer...)
    """

    def __init__(self, script):
        self.script = list(script)
        self.requests: list[dict] = []

    def _kind(self, messages) -> str:
        if not str(messages[0].get("content") or "").startswith(MAIN_SYSTEM_START):
            return "other"
        return "analysis" if messages[-1].get("content") == al.ANALYSIS_REQUEST else "step"

    def chat_stream(self, model, messages, tools=None, think=None, options=None):
        kind = self._kind(messages)
        self.requests.append({"kind": kind, "messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools),
                              "options": dict(options or {})})
        if kind == "analysis":
            chunks = text_chunk(ANALYSIS)
        elif kind == "step":
            chunks = self.script.pop(0) if self.script else text_chunk("Done: accented titles are transliterated.")
        else:
            chunks = text_chunk('{"ok": true, "problems": []}')

        async def stream():
            for chunk in chunks:
                if isinstance(chunk, Exception):
                    raise chunk
                yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None):
        self.requests.append({"kind": "side", "messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools),
                              "options": dict(options or {})})
        if str(messages[-1].get("content") or "").startswith("[Requirements]"):
            return {"content": REQUIREMENTS}
        return {"content": '{"ok": true, "problems": []}'}

    def of(self, *kinds) -> list[dict]:
        return [r for r in self.requests if r["kind"] in kinds]


def offline(services, model_info, recorder, num_ctx):
    # A fixed context (num_ctx): the window is compacted inside it, the history never grows it (context_growth)
    services.context_builder.history_ceiling = None
    async def get_model(name):
        return model_info if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": num_ctx}

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    async def allow(*args, **kwargs):
        return True

    tools = [services.tools.get(name) for name in ("read_file", "edit_file", "run_tests", "start_debugging")]

    async def select(*args, **kwargs):
        return list(tools)

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.settings.agent.python_executable = sys.executable
    services.settings.agent.trace = "always"
    services.settings.agent.coding_trust_failing_test = False     # every note of the protocol, as this test lists them
    services.recall = None
    services.skills = None
    services.ollama.chat_stream = recorder.chat_stream
    services.ollama.chat = recorder.chat
    services.ollama.embed = nothing
    services.permissions.request = allow
    return tools


def make_project(root: Path) -> Path:
    project = root / "slugproject"
    (project / "slugkit").mkdir(parents=True)
    (project / "tests").mkdir()
    (project / "CarlEgid.md").write_text("# Slug project\n\n- Run the tests with pytest.\n- Keep the API stable.\n",
                                         encoding="utf-8")
    (project / "slugkit" / "CarlEgid.md").write_text("Folder rules for slugkit: keep every function pure, "
                                                     "no I/O at import time.\n", encoding="utf-8")
    (project / "slugkit" / "__init__.py").write_text(SLUGKIT, encoding="utf-8")
    (project / "tests" / "test_slug.py").write_text(TESTS, encoding="utf-8")
    (project / "conftest.py").write_text("", encoding="utf-8")
    (project / "pyproject.toml").write_text('[project]\nname = "slugkit"\nversion = "0.1.0"\n'
                                            'requires-python = ">=3.9"\n', encoding="utf-8")
    return project


async def drain(stream):
    events = []
    async for sse in stream:
        events.append(json.loads(sse[6:]))
    return events


def turn_request(conversation_id, text, **kwargs):
    return ChatTurnRequest(conversation_id=conversation_id, message=text, model=MODEL, language="en",
                           verification="standard", hints=True, **kwargs)


def extends(previous: list[dict], current: list[dict]) -> bool:
    return len(current) >= len(previous) and current[:len(previous)] == previous


def boundaries(steps: list[dict]) -> list[int]:
    """Indexes k of the step requests that do NOT extend request k-1 exactly."""
    return [k for k in range(1, len(steps)) if not extends(steps[k - 1]["messages"], steps[k]["messages"])]


def debugging_script():
    return [
        call_chunk("run_tests", {"target": "tests/test_slug.py"}),
        call_chunk("read_file", {"path": "slugkit/__init__.py"},
                   content="Hypotheses:\n1. the regex drops the non-ASCII letters\n2. lower() changes the accents"),
        call_chunk("edit_file", {"path": "slugkit/__init__.py", "old_text": FIX_OLD, "new_text": FIX_NEW}),
        call_chunk("run_tests", {"target": "tests/test_slug.py"}),
        text_chunk("Fixed: slugify transliterates accented letters before building the slug."),
    ]


# --------------------------------------------------------------------------- #
# 1. Every step request extends the previous one (realistic coding turn)
# --------------------------------------------------------------------------- #

def test_coding_turn_requests_are_exact_prefix_extensions(services, tmp_path):
    model_info = ModelInfo(name=MODEL, capabilities=["tools"], context_length=65536)
    recorder = RecordingModel(debugging_script() + [
        # turn 2: a short follow-up question
        text_chunk("The regex kept only a-z, so the accented letters became separators."),
    ])
    offline(services, model_info, recorder, num_ctx=32768)
    project = make_project(tmp_path)
    conversation = services.conversations.create_conversation()
    cid = conversation["id"]
    services.conversations.update_conversation(cid, code_folder=str(project))
    runner = ChatRunner(services)

    async def scenario():
        first = await drain(runner.stream_turn(turn_request(cid, REQUEST)))
        await asyncio.sleep(0)
        count = len(recorder.requests)
        second = await drain(runner.stream_turn(turn_request(cid, "Thanks. In one sentence, why did it fail?")))
        await asyncio.sleep(0)
        return first, second, count

    first, second, count = asyncio.run(scenario())
    for events in (first, second):
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
        assert events[-1]["type"] == "done"
    assert "unicodedata" in (project / "slugkit" / "__init__.py").read_text(encoding="utf-8")

    turn1 = recorder.requests[:count]
    steps = [r for r in turn1 if r["kind"] == "step"]
    assert len(steps) >= 5

    # Same system prompt, same tool definitions, same num_ctx at every step: byte-identical
    assert len({json.dumps(r["messages"][0], sort_keys=True) for r in steps}) == 1
    assert all(r["tools"] == steps[0]["tools"] for r in steps) and steps[0]["tools"]
    assert len({r["options"]["num_ctx"] for r in steps}) == 1

    # Every step extends the previous step EXACTLY (no block trim with this context)
    assert boundaries(steps) == []

    # The requirements question and the initial analysis share the prefix of step 1 (their own request aside)
    side = [r for r in turn1 if r["kind"] == "side" and r["messages"][-1]["content"].startswith("[Requirements]")]
    analysis = [r for r in turn1 if r["kind"] == "analysis"]
    assert len(side) == 1 and len(analysis) == 1
    assert extends(side[0]["messages"][:-1], analysis[0]["messages"][:-1])
    assert extends(analysis[0]["messages"][:-1], steps[0]["messages"])
    assert turn1.index(side[0]) < turn1.index(analysis[0]) < turn1.index(steps[0])

    # The note of the turn is fixed at the FIRST request (the requirements question) and never edited
    request_message = next(m for m in side[0]["messages"] if m["role"] == "user" and REQUEST[:40] in m["content"])
    assert "Explain my choices" in request_message["content"]                  # hints note
    for r in steps:
        assert request_message in r["messages"]

    # Everything learnt later was APPENDED as notes after the request, and stays in place at every step
    last = steps[-1]["messages"]
    notes = [m["content"] for m in last if m["role"] == "user"]
    expected = {
        "requirements": "## Requirements of this request",
        # the request names an existing failing test: it is the reproduction, no acceptance test is asked for (G1.1)
        "named test": "[Reproduction] The failing test the request names",
        "debug protocol": "[Debugging protocol active for this bug]",
        "analysis": al.ANALYSIS_TITLE,
        "folder instructions": "[Folder instructions for",
        "debug stage": "[Debugging: stage",
    }
    for name, marker in expected.items():
        assert any(text.startswith(marker) for text in notes), f"{name} note missing"
    assert any("Folder rules for slugkit" in text for text in notes)
    assert not any(text.startswith("[Acceptance tests first]") for text in notes)
    # A note, once sent, is never dropped at the next step: each one appears in every later request
    for k, r in enumerate(steps):
        for message in r["messages"]:
            if message["role"] == "user":
                assert all(message in later["messages"] for later in steps[k:])

    # Stored notes are not chat messages: the visible history has only the real ones
    stored = services.conversations.list_messages(cid)
    assert not any(str(m.get("content") or "").startswith("[Debugging protocol") for m in stored)

    # Turn 2 starts from exactly what turn 1 sent last (plus its answers and the new request) ...
    turn2_steps = [r for r in recorder.requests[count:] if r["kind"] == "step"]
    assert turn2_steps and extends(last, turn2_steps[0]["messages"])
    # ... with the same rendering of turn 1 (note of turn 1 on its request, its step notes in place)
    assert request_message in turn2_steps[0]["messages"]

    # Trace of the turn: shared prefix = whole previous request for every step after the first
    trace_dir = Path(services.settings.paths.data_dir) / "traces"
    records = [json.loads(line) for path in sorted(trace_dir.rglob("*.jsonl")) for line in path.read_text().splitlines()]
    step_calls = [r for r in records if r.get("type") == "call" and r.get("kind") == "step"]
    assert step_calls


def test_block_trims_are_the_only_exceptions_and_are_rare(services, tmp_path, monkeypatch):
    """Small context: mid-turn trims happen; only the steps right after a trim may break the extension."""
    from engine.tools.framework.base import ToolResult

    model_info = ModelInfo(name=MODEL, capabilities=["tools"], context_length=65536)
    reads = [call_chunk("read_file", {"path": f"slugkit/part_{n}.py"}) for n in range(14)]
    recorder = RecordingModel(reads + [text_chunk("Done: everything was read.")])
    offline(services, model_info, recorder, num_ctx=16384)
    services.settings.agent.task_state_compaction = False         # plain trims (compaction tested elsewhere)
    project = make_project(tmp_path)
    for n in range(14):
        (project / "slugkit" / f"part_{n}.py").write_text(f"# part {n}\n" + "VALUE = 1  # line\n" * 160,
                                                          encoding="utf-8")
    cid = services.conversations.create_conversation()["id"]
    services.conversations.update_conversation(cid, code_folder=str(project))
    trims_at: list[int] = []
    original = al.AgentLoop._step_messages

    async def watched(self, parts, turn_note, extra_tokens=0):
        state = self._window_state()
        before = state.trims if state is not None else 0
        result = await original(self, parts, turn_note, extra_tokens)
        state = self._window_state()
        if state is not None and state.trims != before:
            trims_at.append(len([r for r in recorder.requests if r["kind"] == "step"]))
        return result

    monkeypatch.setattr(al.AgentLoop, "_step_messages", watched)
    events = asyncio.run(drain(ChatRunner(services).stream_turn(
        turn_request(cid, "Read every module of slugkit one by one and tell me what VALUE is."))))
    assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    steps = recorder.of("step")
    assert len(steps) >= 10
    found = boundaries(steps)
    assert trims_at, "the scenario must trim the window at least once"
    assert set(found) <= set(trims_at)                     # nothing else breaks the prefix
    assert len(found) <= len(steps) // 4                   # rare: block trims, never one per step
    # The prompt never exceeds the budget of the context builder (no silent truncation by the backend)
    for r in steps:
        assert sum(len(m.get("content") or "") for m in r["messages"]) / 3.5 < 16384


# --------------------------------------------------------------------------- #
# 2. Tool-call parse errors of the backend
# --------------------------------------------------------------------------- #

def test_parse_error_detection():
    assert al.is_tool_call_parse_error(OllamaError(PARSE_ERROR))
    assert al.is_tool_call_parse_error(OllamaError("Ollama 500: error parsing tool call: raw='{\"name\"', err=EOF"))
    assert al.is_tool_call_parse_error(RuntimeError("failed to parse tool call arguments"))
    assert not al.is_tool_call_parse_error(OllamaError("Ollama did not answer within 900 s"))
    assert not al.is_tool_call_parse_error(OllamaError("model 'x' not found"))
    assert not al.is_tool_call_parse_error(asyncio.CancelledError())


def run_recovery_turn(services, tmp_path, script, text_tools_after=0):
    """text_tools_after: agent.text_tools_after_parse_errors (0 = the native retries of every step, as before)."""
    model_info = ModelInfo(name=MODEL, capabilities=["tools"], context_length=65536)
    recorder = RecordingModel(script)
    offline(services, model_info, recorder, num_ctx=32768)
    services.settings.agent.text_tools_after_parse_errors = text_tools_after
    project = make_project(tmp_path)
    cid = services.conversations.create_conversation()["id"]
    services.conversations.update_conversation(cid, code_folder=str(project))
    events = asyncio.run(drain(ChatRunner(services).stream_turn(
        turn_request(cid, "Fix the bug in slugkit/__init__.py: accented titles lose their letters.", effort="fast"))))
    return recorder, events, project, cid


def test_parse_error_retried_once_with_a_note_on_the_same_prefix(services, tmp_path):
    recorder, events, project, cid = run_recovery_turn(services, tmp_path, [
        call_chunk("read_file", {"path": "slugkit/__init__.py"}),
        error_chunk(),
        call_chunk("edit_file", {"path": "slugkit/__init__.py", "old_text": FIX_OLD, "new_text": FIX_NEW}),
        call_chunk("run_tests", {"target": "tests/test_slug.py"}),
        text_chunk("Fixed."),
    ])
    assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    assert "unicodedata" in (project / "slugkit" / "__init__.py").read_text(encoding="utf-8")
    steps = recorder.of("step")
    failed, retry = steps[1], steps[2]
    assert retry["messages"][:-1] == failed["messages"]                    # SAME prefix ...
    assert retry["messages"][-1] == {"role": "user", "content": al.MALFORMED_CALL_NOTE}   # ... plus the note
    assert retry["tools"] == failed["tools"]
    assert boundaries(steps) == []                     # the note is kept: the next steps extend the retry
    assert any(e["type"] == "status" and "malformed" in e["text"] for e in events)


def test_parse_error_twice_falls_back_to_tools_as_text(services, tmp_path):
    text_call = ('<tool_call>{"name": "edit_file", "arguments": {"path": "slugkit/__init__.py", '
                 f'"old_text": {json.dumps(FIX_OLD)}, "new_text": {json.dumps(FIX_NEW)}}}}}</tool_call>')
    recorder, events, project, cid = run_recovery_turn(services, tmp_path, [
        call_chunk("read_file", {"path": "slugkit/__init__.py"}),
        error_chunk(),
        error_chunk(),
        text_chunk(text_call),
        call_chunk("run_tests", {"target": "tests/test_slug.py"}),
        text_chunk("Fixed."),
    ])
    assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    assert "unicodedata" in (project / "slugkit" / "__init__.py").read_text(encoding="utf-8")   # parsed and run
    steps = recorder.of("step")
    first_retry, text_mode = steps[2], steps[3]
    assert first_retry["tools"] and text_mode["tools"] is None                 # tools disabled in the request
    assert text_mode["messages"][:-1] == first_retry["messages"]
    described = text_mode["messages"][-1]["content"]
    assert "<tool_call>" in described and "- edit_file(" in described and "path*: string" in described
    assert [r for r in steps[4:]] and all(r["tools"] == first_retry["tools"] for r in steps[4:])   # native again


def test_parse_error_three_times_ends_the_step_but_not_the_turn(services, tmp_path):
    recorder, events, project, cid = run_recovery_turn(services, tmp_path, [
        call_chunk("read_file", {"path": "slugkit/__init__.py"}),
        call_chunk("edit_file", {"path": "slugkit/__init__.py", "old_text": FIX_OLD, "new_text": FIX_NEW}),
        error_chunk(), error_chunk(), error_chunk(),
        error_chunk(), error_chunk(), error_chunk(),
    ])
    assert events[-1]["type"] == "done"
    assert not [e for e in events if e["type"] == "error"]                     # the turn is not lost
    stored = services.conversations.list_messages(cid)
    notices = [m for m in stored if m["role"] == "assistant" and "malformed tool call" in (m["content"] or "")]
    assert notices and "could not parse it" in notices[0]["content"]
    # The final verification still ran on the edited file (verification card attached to the turn)
    cards = [a for m in stored for a in (m.get("attachments") or []) if a.get("kind") == "verification"]
    assert cards
    run = services.task_store.latest_run(cid) if getattr(services, "task_store", None) is not None else None
    assert run is None or run["status"] == "error"                       # the Run page says what happened


# --------------------------------------------------------------------------- #
# 3. Context budget and compaction usage
# --------------------------------------------------------------------------- #

def test_history_budget_follows_the_context_actually_sent():
    from engine.llm.context.context_builder import ContextBuilder, reply_reserve

    builder = ContextBuilder(16384)
    model = ModelInfo(name="m", capabilities=["tools"], context_length=65536)
    system = "x" * 9100                                                       # ~2600 tokens
    # Raised by the planner to 20480: the budget follows it (it was capped at the 16384 default: ~1800 tokens of
    # history left after ~7900 tokens of tool definitions)
    assert builder.history_budget(model, system, 20480) == 20480 - reply_reserve(20480) - 2600
    assert builder.history_budget(model, system) == 16384 - reply_reserve(16384) - 2600
    small = ModelInfo(name="s", capabilities=["tools"], context_length=8192)
    assert builder.history_budget(small, system, 20480) == 8192 - reply_reserve(8192) - 2600


@pytest.mark.parametrize("fixed", [0, 3000, 11500, 20000, 50000])
def test_required_context_leaves_the_working_room_after_the_reply_reserve(fixed):
    from engine.llm.context.context_builder import reply_reserve

    window = al.required_context(fixed)
    assert window % al.CONTEXT_STEP == 0
    assert window - reply_reserve(window) - fixed >= al.WORKING_ROOM_TOKENS
    smaller = window - al.CONTEXT_STEP                                          # and it is the smallest such size
    assert smaller <= 0 or smaller - reply_reserve(smaller) - fixed < al.WORKING_ROOM_TOKENS


def test_required_context_documented_example():
    # system prompt ~2600 + tools ~7900 + note ~1000 tokens: 20480 leaves 20480 - 2560 (chat reply reserve) - 11500
    # = 6420 tokens of history (with the old fixed 25% reserve it needed 24576); a coding step reserves 3072: 20480 too
    assert al.required_context(11500) == 20480
    assert al.required_context(11500, reply_tokens=3072) == 20480


def test_compaction_call_records_its_usage(services):
    from engine.agents.loop.task_state_compactor import TaskStateCompactor

    class UsageClient:
        async def chat_usage(self, model, messages, tools=None, think=None, options=None):
            return ({"content": "1. Goal: fix slugify.\n2. Files: slugkit/__init__.py\n5. Pending: run the tests "
                                "again and report the result."},
                    {"prompt_eval_count": 9000, "eval_count": 120, "eval_duration": 2_000_000_000,
                     "prompt_eval_duration": 300_000_000, "done_reason": "stop"})

    compactor = TaskStateCompactor(UsageClient(), ModelInfo(name="m", capabilities=["tools"]))
    summary = asyncio.run(compactor.summarize([{"role": "user", "content": "x"}], {"num_ctx": 8192}, None))
    assert summary.startswith("1. Goal") and compactor.last_usage["eval_count"] == 120
    assert compactor.last_usage["prompt_eval_count"] == 9000

    class PlainClient:                                                          # older clients: no usage, still works
        async def chat(self, model, messages, tools=None, think=None, options=None):
            return {"content": "1. Goal: fix slugify in slugkit. 2. Files: slugkit/__init__.py. 5. Pending: run the tests again and report the result."}

    plain = TaskStateCompactor(PlainClient(), ModelInfo(name="m", capabilities=["tools"]))
    assert asyncio.run(plain.summarize([{"role": "user", "content": "x"}], {"num_ctx": 8192}, None))
    assert plain.last_usage == {}


def test_ollama_chat_usage_collects_the_stream():
    from engine.llm.backends.ollama_client import OllamaClient

    client = OllamaClient("http://127.0.0.1:1")

    async def chat_stream(model, messages, tools=None, think=None, options=None):
        yield {"message": {"content": "Hello "}, "done": False}
        yield {"message": {"content": "world", "tool_calls": [{"function": {"name": "t", "arguments": {}}}]},
               "done": True, "prompt_eval_count": 50, "eval_count": 2, "eval_duration": 10, "done_reason": "stop"}

    client.chat_stream = chat_stream
    reply, usage = asyncio.run(client.chat_usage("m", []))
    assert reply["content"] == "Hello world" and reply["tool_calls"]
    assert usage == {"prompt_eval_count": 50, "eval_count": 2, "eval_duration": 10, "done_reason": "stop"}


def test_step_notes_are_dropped_with_their_turn_at_a_compaction():
    from engine.llm.context.context_builder import WindowState, plan_window

    def pair(seq, role, content, **extra):
        return {"seq": seq, "role": role, "content": content, **extra}, {"role": role, "content": content}

    history = [pair(1, "user", "first request"), pair(1.001, "user", "[note of turn 1]", step_note=True),
               pair(2, "assistant", "answer 1"), pair(3, "user", "second request"),
               pair(3.001, "user", "[note of turn 2]", step_note=True)]
    state = WindowState()
    kept = [m["content"] for _, m in plan_window(history, 100_000, state)]
    # First plan = a compaction: notes of past turns go, the note of the current turn stays
    assert "[note of turn 1]" not in kept and "[note of turn 2]" in kept and "first request" in kept
    again = [m["content"] for _, m in plan_window(history + [pair(4, "assistant", "x")], 100_000, state)]
    assert again[:len(kept)] == kept                                            # and nothing moves afterwards


def test_notes_with_a_prefix_are_dropped_from_the_chat(services):
    """A self-claim correction quotes the false sentence: once the answer is delivered it leaves the chat."""
    from engine.agents.runs import transcripts

    conversation = services.conversations.create_conversation(title="t")["id"]
    message = services.conversations.add_message(conversation, "user", "come ti senti?")["id"]
    transcripts.save_step_note(services.database, conversation, message, "[System note] Before it was shown, x")
    transcripts.save_step_note(services.database, conversation, message, "[Recalled] y")
    assert transcripts.drop_step_notes(services.database, conversation, "[System note] Before it was shown") == 1
    assert [note for _, note in transcripts.load_step_notes(services.database, conversation)[message]] == ["[Recalled] y"]
