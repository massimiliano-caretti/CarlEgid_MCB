"""
Robustness of the agent loop: turn trace, context-full warning, tool calls cut by the output limit,
mid-turn compaction with a durable task state, GPU/memory contention diagnosis, clear timeouts.

Fake model clients only (no Ollama, no GPU).
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import time
from types import SimpleNamespace

import httpx
import pytest

from engine.agents.loop.task_state_compactor import (
    COMPACTION_PROMPT, MIN_SUMMARY_CHARS, TASK_STATE_LABEL, compaction_request, summary_budget,
)
from engine.agents.runs.turn_trace import TurnTrace, clean_old_traces, list_traces, rebuild_requests, trace_file
from engine.llm.residency import contention
from engine.llm.context.context_builder import (
    ContextBuilder, WindowState, estimate_tokens, plan_window, reply_reserve,
)
from engine.llm.residency.memory_planner import GpuMemory, MemoryPlanner
from engine.llm.catalogue.model_registry import ModelInfo

NUM_CTX = 16384
TOOL_OUTPUT_CHARS = 3200
SUMMARY = ("Goal: read all the files of the project and explain them.\n"
           "Files inspected: file_2.py lines 1-200, file_3.py lines 1-200.\nPending: read the remaining files.")


# --------------------------------------------------------------------------- #
# Fake model server and harness
# --------------------------------------------------------------------------- #

class FakeOllama:
    """Scripted answers: a tool call per step, then a final text; records requests and side questions."""

    def __init__(self):
        self.requests: list[dict] = []
        self.side_requests: list[dict] = []
        self.loaded: dict[str, int] = {}
        self.gpu = SimpleNamespace(generation_busy=False)
        self.tool_steps = 0
        self.final_extra: dict = {}            # extra fields of the final chunk (counts, done_reason)
        self.script: list[dict] | None = None  # explicit per-step (message, final extra)
        self.side_answer: dict | Exception = {"content": SUMMARY}
        self.first_chunk_delay = 0.0
        self._step = 0

    def start_turn(self, tool_steps: int) -> None:
        self.tool_steps, self._step = tool_steps, 0

    async def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.requests.append({"messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools), "options": dict(options)})
        self.loaded[model] = options["num_ctx"]
        if self.first_chunk_delay:
            await asyncio.sleep(self.first_chunk_delay)
        self._step += 1
        if self.script is not None:
            message, extra = self.script[min(self._step, len(self.script)) - 1]
        else:
            extra = self.final_extra
            if self._step <= self.tool_steps:
                message = {"content": "", "tool_calls": [{"function": {
                    "name": "read_file", "arguments": {"path": f"file_{len(self.requests)}.py"}}}]}
            else:
                message = {"content": "Done: everything was read."}
        yield {"message": message, "done": True, "prompt_eval_count": 0, "eval_count": 0, "done_reason": "stop", **extra}

    async def chat(self, model, messages, tools=None, think=None, options=None):
        self.side_requests.append({"messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools),
                                   "options": dict(options or {}), "think": think})
        if isinstance(self.side_answer, Exception):
            raise self.side_answer
        return dict(self.side_answer)

    async def list_running(self):
        return [{"name": name, "model": name, "context_length": ctx} for name, ctx in self.loaded.items()]


def model_info() -> ModelInfo:
    return ModelInfo(name="coder:30b", capabilities=["tools"], context_length=NUM_CTX)


@pytest.fixture()
def harness(services, monkeypatch):
    from engine.agents.loop.agent_loop import AgentLoop
    from engine.tools.framework.base import ToolResult

    fake = FakeOllama()
    services.ollama = fake
    services.context_builder = ContextBuilder(NUM_CTX)
    planner = MemoryPlanner(fake, NUM_CTX)

    async def no_gpu():
        return GpuMemory()

    planner.gpu = no_gpu
    services.memory_planner = planner

    async def summary_for(conversation_id, dropped):
        return f"Summary of {len(dropped)} messages" if dropped else ""

    monkeypatch.setattr(services.short_term_memory, "summary_for", summary_for)
    executed: list[dict] = []

    async def fake_tool_run(self, call):
        executed.append(call)
        body = (f"# content of {call['arguments'].get('path')}\n" + "x = 1  # line of code\n" * 200)[:TOOL_OUTPUT_CHARS]
        return ToolResult(body), False

    monkeypatch.setattr(AgentLoop, "_run_tool_safely", fake_tool_run)
    services.settings.agent.first_token_warning_s = 0
    conversation = services.conversations.create_conversation()
    return SimpleNamespace(services=services, fake=fake, conversation_id=conversation["id"], executed=executed,
                           events=[])


async def run_turn(h, user_text: str, tool_steps: int, options: dict | None = None):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.prompts.prompts import PromptParts
    from engine.agents.runs.transcripts import PersistentTranscript
    from engine.tools.framework.base import ToolContext

    services = h.services
    services.conversations.add_message(h.conversation_id, "user", user_text)
    transcript = PersistentTranscript(services, h.conversation_id)
    stable = "You are a coding agent.\n" + "Rule: be precise and verify everything.\n" * 60

    async def build_prompt():
        summary = f"\n## Summary\n{transcript.conversation_summary}" if transcript.conversation_summary else ""
        return PromptParts(stable + summary, "[Context of the turn] time: 10:00; memories: none")

    model = model_info()
    planned = await services.memory_planner.options_for(model, services.context_builder.context_window(model))
    await transcript.prepare_summary(model, (await build_prompt()).full, planned["num_ctx"])

    async def emit(event):
        h.events.append(event)

    context = ToolContext(conversation_id=h.conversation_id, model_name=model.name, services=services, emit=emit)
    h.fake.start_turn(tool_steps)
    loop = AgentLoop(services, AgentConfig(model=model, tools=[services.tools.get("read_file")], max_steps=tool_steps + 5,
                                           options=options or {}),
                     transcript, context, build_prompt)
    final = await loop.run()
    return loop, final


def statuses(h) -> list[str]:
    return [e.data.get("text", "") for e in h.events if e.type == "status"]


def fill_history(h, pairs: int = 4) -> None:
    for index in range(pairs):
        h.services.conversations.add_message(h.conversation_id, "user", f"Earlier question {index}: " + "words " * 300)
        h.services.conversations.add_message(h.conversation_id, "assistant", f"Earlier answer {index}: " + "text " * 600)


def is_extension(previous: list[dict], current: list[dict]) -> bool:
    return len(current) >= len(previous) and current[:len(previous)] == previous


# --------------------------------------------------------------------------- #
# 1. Turn trace and context-full warning
# --------------------------------------------------------------------------- #

def test_trace_records_every_call_with_diffs_and_metadata(harness):
    h = harness
    h.services.settings.agent.trace = "always"
    h.fake.final_extra = {"prompt_eval_count": 1200, "eval_count": 40, "total_duration": 5_000_000,
                          "eval_duration": 3_000_000, "done_reason": "stop"}
    loop, final = asyncio.run(run_turn(h, "Read two files.", tool_steps=2))
    assert final.startswith("Done")
    path = loop.trace.path
    assert path.exists() and path.parent.name == h.conversation_id
    records = [json.loads(line) for line in path.read_text().splitlines()]
    calls = [r for r in records if r["type"] == "call"]
    assert len(calls) == 3
    first, second = calls[0], calls[1]
    assert first["model"] == "coder:30b" and first["options"]["num_ctx"] == h.fake.requests[0]["options"]["num_ctx"]
    assert first["shared_prefix"] == 0 and "tools" in first and first["tools"]
    assert second["shared_prefix"] == first["message_count"] and "tools" not in second     # diff only, tools unchanged
    assert first["prompt_eval_count"] == 1200 and first["eval_count"] == 40 and first["done_reason"] == "stop"
    assert first["durations_ns"]["total_duration"] == 5_000_000
    assert first["tool_calls"][0]["name"] == "read_file" and calls[-1]["tool_calls"] == []
    # The exact messages of every request can be rebuilt from the diffs
    assert rebuild_requests(path) == [r["messages"] for r in h.fake.requests]
    assert not any(r["type"] == "event" and r["kind"] == "context_almost_full" for r in records)


def test_errors_mode_writes_only_turns_with_a_problem(harness):
    h = harness
    assert h.services.settings.agent.trace == "errors"            # default
    loop, _ = asyncio.run(run_turn(h, "Read one file.", tool_steps=1))
    assert not loop.trace.path.exists()
    # Prompt at 96% of num_ctx: warning shown to the user, logged in the trace, the turn is written
    h.fake.final_extra = {"prompt_eval_count": int(0.96 * NUM_CTX)}
    loop, _ = asyncio.run(run_turn(h, "Read another file.", tool_steps=1))
    warnings = [s for s in statuses(h) if s.startswith("Context almost full")]
    assert len(warnings) == 1                                     # once per turn, not at every step
    records = [json.loads(line) for line in loop.trace.path.read_text().splitlines()]
    event = next(r for r in records if r["type"] == "event" and r["kind"] == "context_almost_full")
    assert event["num_ctx"] == h.fake.requests[-1]["options"]["num_ctx"]
    assert sum(1 for r in records if r["type"] == "call") == 2    # the whole turn, also the calls before the warning


def test_trace_off_and_cleanup_and_owner_route(isolated_settings, tmp_path, monkeypatch):
    trace = TurnTrace(tmp_path / "traces", "chat1", False)       # YAML `off` is read as False
    assert trace.mode == "off" and not trace.enabled
    trace.record_call(model="m", options={}, messages=[{"role": "user", "content": "x"}], tools=None)
    assert trace.flush() is None and not (tmp_path / "traces").exists()

    root = tmp_path / "traces"
    old = root / "chat1" / "20200101-000000_aaaaaa.jsonl"
    old.parent.mkdir(parents=True)
    old.write_text("{}\n")
    recent = root / "chat1" / "20990101-000000_bbbbbb.jsonl"
    recent.write_text("{}\n")
    past = time.time() - 30 * 86400
    os.utime(old, (past, past))
    assert clean_old_traces(root, 7, force=True) == 1
    assert [t["name"] for t in list_traces(root, "chat1")] == [recent.name]
    assert trace_file(root, "chat1", "latest") == recent
    assert trace_file(root, "chat1", "../../etc/passwd") is None
    assert trace_file(root, "../chat1", recent.name) is None                     # no way out of the traces folder

    from fastapi.testclient import TestClient
    from engine.main import create_app

    async def no_model_startup(*args, **kwargs):
        pass

    # The owner/traces route needs no model discovery or embedding requests in this offline test.
    monkeypatch.setattr("engine.app.warm_up.background_startup", no_model_startup)
    app = create_app()
    real_root = isolated_settings.paths.data_dir / "traces" / "chatX"
    real_root.mkdir(parents=True)
    (real_root / "20990101-000000_cccccc.jsonl").write_text('{"type": "call"}\n')
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        assert local.get("/api/traces/chatX").json()[0]["name"] == "20990101-000000_cccccc.jsonl"
        assert local.get("/api/traces/chatX/latest").text == '{"type": "call"}\n'
        assert local.get("/api/traces/chatX/nothing.jsonl").status_code == 404
        local.post("/api/auth/register", json={"username": "padrone", "password": "segreta123-test-passphrase"})
        lan = TestClient(app, client=("192.168.1.50", 50001))
        member = lan.post("/api/auth/register", json={"username": "ospite", "password": "segreta123-test-passphrase"}).json()
        headers = {"Authorization": f"Bearer {member['token']}"}
        assert lan.get("/api/traces/chatX/latest", headers=headers).status_code == 403    # owner only


# --------------------------------------------------------------------------- #
# 2. Tool calls cut by the output limit
# --------------------------------------------------------------------------- #

def test_length_truncated_tool_calls_are_not_executed(harness):
    from engine.agents.loop.agent_loop import TRUNCATED_CALL_NOTE

    h = harness
    cut_call = {"content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "big.py"}}}]}
    h.fake.script = [
        (cut_call, {"done_reason": "length", "prompt_eval_count": 3000, "eval_count": 256}),
        ({"content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "small.py"}}}]}, {}),
        ({"content": "Done: everything was read."}, {}),
    ]
    loop, final = asyncio.run(run_turn(h, "Edit the big file.", tool_steps=0, options={"num_predict": 256}))
    assert final.startswith("Done")
    assert [c["arguments"]["path"] for c in h.executed] == ["small.py"]         # the cut call never ran
    history = h.services.conversations.list_messages(h.conversation_id)
    notes = [m for m in history if m["role"] == "tool" and m["content"] == TRUNCATED_CALL_NOTE]
    assert len(notes) == 1 and notes[0]["tool_name"] == "read_file"
    # The model sees the note as the result of its call, right after it
    second = h.fake.requests[1]["messages"]
    assert second[-1]["role"] == "tool" and second[-1]["content"] == TRUNCATED_CALL_NOTE
    # The output limit of CarlEgid is raised once for the retry, then back to normal
    assert [r["options"].get("num_predict") for r in h.fake.requests] == [256, 512, 256]
    events = [e.type for e in h.events]
    assert "tool_result" in events


def test_truncation_with_full_context_does_not_raise_the_limit(harness):
    h = harness
    call = {"content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "a.py"}}}]}
    h.fake.script = [
        (call, {"done_reason": "length", "prompt_eval_count": NUM_CTX - 10, "eval_count": 10}),
        ({"content": "Done: stopped."}, {}),
    ]
    asyncio.run(run_turn(h, "Edit.", tool_steps=0))
    assert h.executed == []
    # agent.step_output_ceiling, the same at both steps: a full context is no reason to raise it
    ceiling = h.services.settings.agent.step_output_ceiling
    assert [r["options"].get("num_predict") for r in h.fake.requests] == [ceiling, ceiling]


def test_unidentified_truncated_call_gets_a_system_note(harness):
    h = harness
    h.fake.script = [
        ({"content": "", "tool_calls": [{"function": {"arguments": "{\"pa"}}]}, {"done_reason": "length", "eval_count": 50}),
        ({"content": "Done: nothing to do."}, {}),
    ]
    asyncio.run(run_turn(h, "Edit.", tool_steps=0))
    assert h.executed == []
    assert any("cut off by the output length limit" in m["content"] for m in h.fake.requests[1]["messages"]
               if m["role"] == "user")


def test_backends_map_length_into_done_reason():
    from engine.llm.backends.llamacpp import StreamMapper

    mapper = StreamMapper("m")
    mapper.feed({"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": "edit_file", "arguments": "{\"pa"}}]},
                              "finish_reason": "length"}]})
    final = mapper.final()
    assert final["done_reason"] == "length" and final["message"]["tool_calls"]
    mapper = StreamMapper("m")
    mapper.feed({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]})
    assert mapper.final()["done_reason"] == "stop"


# --------------------------------------------------------------------------- #
# 3. Mid-turn compaction with a durable task state
# --------------------------------------------------------------------------- #

def test_compaction_inserts_task_state_at_the_trim_point(harness):
    h = harness
    fill_history(h)
    # The summarizer also tries to call a tool: it must never run
    h.fake.side_answer = {"content": SUMMARY, "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "x"}}}]}
    loop, final = asyncio.run(run_turn(h, "Read all the files of the project and explain them.", tool_steps=30))
    requests = h.fake.requests
    assert final.startswith("Done") and len(requests) == 31
    assert loop.compactions >= 2 and len(h.fake.side_requests) == loop.compactions
    # A tool call is never executed twice, and the summarizer's tool call never
    assert len(h.executed) == 30 and len({c["arguments"]["path"] for c in h.executed}) == 30

    trims = [i for i in range(1, len(requests))
             if any(TASK_STATE_LABEL in (m.get("content") or "") for m in requests[i]["messages"])
             and not is_extension(requests[i - 1]["messages"], requests[i]["messages"])]
    assert trims
    for index in trims:
        messages = requests[index]["messages"]
        # system prompt | task state | recent tail verbatim
        assert messages[0]["role"] == "system"
        assert messages[1]["role"] == "user" and messages[1]["content"].startswith(TASK_STATE_LABEL)
        assert SUMMARY in messages[1]["content"]
        assert messages[2]["role"] != "tool"
        # The tail is kept verbatim: the last message is the newest tool result
        assert messages[-1]["role"] == "tool" and messages[-1]["content"].startswith("# content of")
    # The summary request extends the previous request (prompt cache), same num_ctx, no thinking, with a budget
    side = h.fake.side_requests[0]
    first_trim = trims[0]
    assert is_extension(requests[first_trim - 1]["messages"], side["messages"])
    assert side["messages"][-1]["content"] == COMPACTION_PROMPT
    assert side["tools"] == requests[0]["tools"]
    assert side["options"]["num_ctx"] == requests[first_trim]["options"]["num_ctx"]
    assert side["options"]["num_predict"] == summary_budget(side["options"]["num_ctx"])
    assert side["think"] is None or side["think"] is False

    # Prefix stability elsewhere: between two compactions every request extends the previous one, and the
    # task state stays byte-identical
    boundaries = [i for i in range(1, len(requests)) if not is_extension(requests[i - 1]["messages"], requests[i]["messages"])]
    assert len(boundaries) <= len(requests) // 3
    for index in range(1, len(requests)):
        if index not in boundaries:
            assert requests[index]["messages"][:len(requests[index - 1]["messages"])] == requests[index - 1]["messages"]
    # Every request fits the budget
    tools_tokens = loop._tools_tokens()
    for request in requests:
        used = sum(estimate_tokens(m) for m in request["messages"]) + tools_tokens
        assert used + reply_reserve(NUM_CTX) <= NUM_CTX + 4 * len(request["messages"])
    assert any("Compacting the context" in s for s in statuses(h))


def test_failed_compaction_falls_back_to_the_plain_trim(harness, services):
    h = harness
    fill_history(h)
    h.fake.side_answer = RuntimeError("backend down")
    h.services.settings.agent.trace = "errors"
    h.services.settings.agent.compaction_structured = False     # the old path (on: a tool-log summary, test_i206b_*)
    loop, final = asyncio.run(run_turn(h, "Read all the files of the project and explain them.", tool_steps=30))
    failed_requests = [r["messages"] for r in h.fake.requests]
    assert final.startswith("Done") and loop.compactions == 0 and h.fake.side_requests
    assert not any(TASK_STATE_LABEL in (m.get("content") or "") for r in failed_requests for m in r)
    assert len(h.executed) == 30
    kinds = [json.loads(line).get("kind") for line in loop.trace.path.read_text().splitlines()]
    assert "compaction_failed" in kinds

    # Exactly today's behaviour: the same requests as with the compaction switched off
    second = services.conversations.create_conversation()
    h2 = SimpleNamespace(**{**vars(h), "conversation_id": second["id"], "executed": [], "events": []})
    h.fake.requests.clear()
    h.services.context_builder = ContextBuilder(NUM_CTX)
    h.services.settings.agent.task_state_compaction = False
    fill_history(h2)
    asyncio.run(run_turn(h2, "Read all the files of the project and explain them.", tool_steps=30))
    plain = [r["messages"] for r in h.fake.requests]
    assert len(plain) == len(failed_requests)
    for a, b in zip(plain, failed_requests):
        assert [m["role"] for m in a] == [m["role"] for m in b]
        assert [m["content"].replace(h2.conversation_id, "") for m in a if m["role"] == "tool"] == \
               [m["content"].replace(h.conversation_id, "") for m in b if m["role"] == "tool"]


def test_too_short_summary_keeps_the_plain_trim(harness):
    h = harness
    fill_history(h)
    h.fake.side_answer = {"content": "OK."}
    h.services.settings.agent.compaction_structured = False     # the old path (on: a tool-log summary, test_i206b_*)
    loop, _ = asyncio.run(run_turn(h, "Read all the files of the project and explain them.", tool_steps=12))
    assert len("OK.") < MIN_SUMMARY_CHARS and loop.compactions == 0
    assert not any(TASK_STATE_LABEL in (m.get("content") or "") for r in h.fake.requests for m in r["messages"])


def test_plan_window_renders_task_state_until_the_next_trim():
    pairs = []

    def add(role, content):
        seq = len(pairs) + 1
        message = {"role": role, "content": content}
        pairs.append(({"seq": seq, "role": role, "content": content}, message))

    for index in range(6):
        add("user", f"q{index} " + "w " * 400)
        add("assistant", f"a{index} " + "t " * 400)
    state = WindowState()
    budget = 2000
    window = plan_window(pairs, budget, state)
    assert state.trims == 1
    state.task_state, state.task_state_seq, state.task_state_new = f"{TASK_STATE_LABEL}\nsummary", state.cut_seq, True
    cut_before = state.cut_seq
    window = plan_window(pairs, budget, state)
    assert window[0][1]["content"].startswith(TASK_STATE_LABEL)
    assert state.cut_seq >= cut_before and state.task_state_seq == state.cut_seq and state.trims == 1
    # Stable while the window grows
    add("user", "next")
    again = plan_window(pairs, budget, state)
    assert again[:len(window)] == window
    # Next trim: the old task state is no longer rendered
    while state.trims == 1 and len(pairs) < 60:
        add("assistant", "z " * 500)
        trimmed = plan_window(pairs, budget, state)
    assert state.trims == 2
    assert not any((m.get("content") or "").startswith(TASK_STATE_LABEL) for _, m in trimmed)
    assert sum(estimate_tokens(m) for _, m in trimmed) <= budget


def test_compaction_request_drops_the_tail_when_it_does_not_fit():
    previous = [{"role": "system", "content": "s" * 3500}, {"role": "user", "content": "u" * 3500}]
    tail = [{"role": "tool", "content": "t" * 35000}]
    request = compaction_request(previous, tail, 8192)
    assert request[:-1] == previous and request[-1]["content"] == COMPACTION_PROMPT
    assert compaction_request(previous, [], 1024) is None
    assert summary_budget(1024) == 256 and summary_budget(16384) == 2048 and summary_budget(8192) == 1024


# --------------------------------------------------------------------------- #
# 4. GPU / memory contention
# --------------------------------------------------------------------------- #

GPU_MEMORY = "8192, 300\n"
COMPUTE_APPS = ("1234, /usr/bin/python3, 5300\n"
                "2222, /snap/ollama/bin/ollama, 1800\n"
                "3333, /opt/llama-server, 900\n"
                "4444, /usr/lib/firefox/firefox, 120\n")


async def fake_runner(args):
    if "--query-gpu=memory.total,memory.free" in args:
        return GPU_MEMORY
    if any(a.startswith("--query-compute-apps") for a in args):
        return COMPUTE_APPS
    return ""


class PsOllama:
    def __init__(self, loaded):
        self._loaded = loaded

    async def loaded_models(self, max_age=0):
        return self._loaded

    def _backends_for(self, model, messages):
        return []


def test_contention_diagnosis_reports_foreign_programs_only(tmp_path):
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal:       32000000 kB\nMemFree:  1000000 kB\nMemAvailable:    2048000 kB\n")
    diagnosis = asyncio.run(contention.diagnose(PsOllama([]), "coder:30b", 60, runner=fake_runner,
                                                exclude_pids={99}, meminfo_path=str(meminfo)))
    assert diagnosis.loaded is False and diagnosis.gpu_free_mb == 300 and diagnosis.ram_free_mb == 2000
    assert [p.pid for p in diagnosis.programs] == [1234, 4444]          # Ollama and llama-server are not foreign
    text = contention.describe(diagnosis)
    assert "still loading or is not loaded" in text
    assert "python3 (pid 1234, 5300 MB)" in text and "firefox (pid 4444, 120 MB)" in text and "ollama" not in text
    assert text.key and text.params["seconds"] == 60                    # localizable

    partial = asyncio.run(contention.diagnose(
        PsOllama([{"name": "coder:30b", "size": 20_000, "size_vram": 5_000}]), "coder:30b", 60,
        runner=fake_runner, exclude_pids={1234}, meminfo_path=str(meminfo)))
    assert partial.loaded and partial.vram_percent == 25
    assert "only 25% of the model is in GPU memory" in contention.describe(partial)

    async def no_nvidia(args):
        return ""

    blind = asyncio.run(contention.diagnose(SimpleNamespace(), "m", 60, runner=no_nvidia, meminfo_path=str(meminfo)))
    assert blind.loaded is None and "nvidia-smi not available" in contention.describe(blind)


def test_slow_first_token_shows_the_diagnosis_and_keeps_waiting(harness, monkeypatch):
    h = harness
    h.services.settings.agent.first_token_warning_s = 0.05
    h.fake.first_chunk_delay = 0.3
    calls = []
    real = contention.diagnose

    async def diagnose(ollama, model, seconds, **kwargs):
        calls.append(model)
        return await real(PsOllama([]), model, seconds, runner=fake_runner, exclude_pids=set())

    monkeypatch.setattr(contention, "diagnose", diagnose)
    loop, final = asyncio.run(run_turn(h, "Hello", tool_steps=0))
    assert final.startswith("Done")                                     # the answer arrived after the warning
    slow = [s for s in statuses(h) if "has not answered for" in s]
    assert len(slow) == 1 and "python3 (pid 1234, 5300 MB)" in slow[0] and calls == ["coder:30b"]

    # Fast answers: no diagnosis at all
    h.events.clear()
    h.fake.first_chunk_delay = 0
    calls.clear()
    asyncio.run(run_turn(h, "Hello again", tool_steps=0))
    assert calls == [] and not [s for s in statuses(h) if "has not answered for" in s]


def test_ollama_timeout_message_is_clear():
    from engine.llm.backends.ollama_client import OllamaClient, OllamaError

    def handler(request):
        raise httpx.ReadTimeout("timed out", request=request)

    client = OllamaClient("http://127.0.0.1:1", timeout_s=42)
    client._client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def consume():
        async for _ in client.chat_stream("m", [{"role": "user", "content": "hi"}]):
            pass

    with pytest.raises(OllamaError) as streamed:
        asyncio.run(consume())
    assert "did not answer within 42 s" in str(streamed.value) and "other programs may be using the GPU" in str(streamed.value)
    with pytest.raises(OllamaError) as single:
        asyncio.run(client.chat("m", [{"role": "user", "content": "hi"}]))
    assert "did not answer within 42 s" in str(single.value)
