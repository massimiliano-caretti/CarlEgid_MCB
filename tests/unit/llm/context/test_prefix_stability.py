"""
Prompt prefix stability and context-size stability.

A fake model client records every request of long agentic turns; the tests check that
  1. each request is the previous one plus the new messages, except at rare block
     boundaries (compactions), which are spaced out;
  2. masking/trimming keep the prompt inside the budget (no silent truncation by Ollama);
  3. the context note of a turn does not change the earlier turns in the next turn;
  4. num_ctx stays the same across the steps (decided once per load of the model);
plus the memory planner (adopting the context of a loaded model, big growth jumps), the
sticky tool list, the side questions of the verifiers and the image cache.
"""

from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace

import pytest

from engine.llm.context.context_builder import (
    KEEP_RECENT_TOOL_OUTPUTS, ContextBuilder, WindowState, estimate_tokens, plan_window, reply_reserve,
)
from engine.llm.residency.memory_planner import GpuMemory, MemoryPlanner
from engine.llm.catalogue.model_registry import ModelInfo

NUM_CTX = 16384
TOOL_OUTPUT_CHARS = 3200          # ~900 tokens: a long result (it is masked when old)


# --------------------------------------------------------------------------- #
# Fake model server
# --------------------------------------------------------------------------- #

class FakeOllama:
    """Records the requests; answers with a tool call per step, then a final text."""

    def __init__(self, tool_steps: int):
        self.requests: list[dict] = []
        self.side_requests: list[dict] = []
        self.loaded: dict[str, int] = {}
        self.gpu = SimpleNamespace(generation_busy=False)
        self.tool_steps = tool_steps
        self._step = 0

    def start_turn(self, tool_steps: int) -> None:
        self.tool_steps, self._step = tool_steps, 0

    async def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.requests.append({"messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools), "options": dict(options)})
        self.loaded[model] = options["num_ctx"]
        self._step += 1
        if self._step <= self.tool_steps:
            message = {"content": "", "tool_calls": [{"function": {"name": "read_file",
                                                                   "arguments": {"path": f"file_{len(self.requests)}.py"}}}]}
        else:
            message = {"content": "Done: everything was read."}
        yield {"message": message, "done": True, "prompt_eval_count": 0, "eval_count": 0}

    async def chat(self, model, messages, tools=None, think=None, options=None):
        self.side_requests.append({"messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools),
                                   "options": dict(options or {})})
        self.loaded[model] = (options or {}).get("num_ctx", self.loaded.get(model))
        return {"content": '{"ok": true, "problems": []}'}

    async def list_running(self):
        return [{"name": name, "model": name, "context_length": ctx} for name, ctx in self.loaded.items()]


def model_info() -> ModelInfo:
    return ModelInfo(name="coder:30b", capabilities=["tools"], context_length=NUM_CTX)


@pytest.fixture()
def harness(services, monkeypatch):
    from engine.tools.framework.base import ToolResult

    fake = FakeOllama(0)
    services.ollama = fake
    services.context_builder = ContextBuilder(NUM_CTX)
    planner = MemoryPlanner(fake, NUM_CTX)

    async def no_gpu():
        return GpuMemory()

    planner.gpu = no_gpu
    services.memory_planner = planner
    summaries: list[list[int]] = []

    async def summary_for(conversation_id, dropped):
        summaries.append([m["seq"] for m in dropped])
        return f"Summary of {len(dropped)} messages" if dropped else ""

    monkeypatch.setattr(services.short_term_memory, "summary_for", summary_for)

    async def fake_tool_run(self, call):
        body = (f"# content of {call['arguments'].get('path')}\n" + "x = 1  # line of code\n" * 200)[:TOOL_OUTPUT_CHARS]
        return ToolResult(body), False

    from engine.agents.loop.agent_loop import AgentLoop
    monkeypatch.setattr(AgentLoop, "_run_tool_safely", fake_tool_run)
    conversation = services.conversations.create_conversation()
    return SimpleNamespace(services=services, fake=fake, conversation_id=conversation["id"], summaries=summaries)


async def run_turn(h, user_text: str, tool_steps: int, turn_index: int, prepare_summary: bool = True):
    """One turn as the chat runner does it: user message, summary at the start, agent loop."""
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
        return PromptParts(stable + summary, f"[Context of turn {turn_index}] time: 10:{turn_index:02d}; memories: none")

    model = model_info()
    if prepare_summary:
        planned = await services.memory_planner.options_for(model, services.context_builder.context_window(model))
        await transcript.prepare_summary(model, (await build_prompt()).full, planned["num_ctx"])

    async def emit(event):
        pass

    context = ToolContext(conversation_id=h.conversation_id, model_name=model.name, services=services, emit=emit)
    h.fake.start_turn(tool_steps)
    loop = AgentLoop(services, AgentConfig(model=model, tools=[services.tools.get("read_file")], max_steps=tool_steps + 5),
                     transcript, context, build_prompt)
    final = await loop.run()
    return loop, final


def is_extension(previous: list[dict], current: list[dict]) -> bool:
    return len(current) >= len(previous) and current[:len(previous)] == previous


def boundaries_of(requests: list[dict]) -> list[int]:
    return [index for index in range(1, len(requests))
            if not is_extension(requests[index - 1]["messages"], requests[index]["messages"])]


# --------------------------------------------------------------------------- #
# 1, 2, 4: long agentic turn with a near-full budget
# --------------------------------------------------------------------------- #

def test_long_turn_keeps_prefix_budget_and_context(harness):
    h = harness
    # Earlier chat that already fills most of the budget
    for index in range(4):
        h.services.conversations.add_message(h.conversation_id, "user", f"Earlier question {index}: " + "words " * 300)
        h.services.conversations.add_message(h.conversation_id, "assistant", f"Earlier answer {index}: " + "text " * 600)

    loop, final = asyncio.run(run_turn(h, "Read all the files of the project and explain them.", tool_steps=30, turn_index=1))
    requests = h.fake.requests
    assert final.startswith("Done") and len(requests) == 31

    tools_tokens = loop._tools_tokens()
    # (2) every request fits the budget: no truncation of the beginning by the backend
    for request in requests:
        used = sum(estimate_tokens(m) for m in request["messages"]) + tools_tokens
        # truncation guard: prompt + reply reserve <= num_ctx
        assert used + reply_reserve(NUM_CTX) <= NUM_CTX + 4 * len(request["messages"])
        assert request["messages"][0]["role"] == "system"
        assert request["messages"][1]["role"] != "tool"            # never an orphan tool result at the start
    # Masking and trimming really happened (the results did not fit all together)
    last = requests[-1]["messages"]
    assert any("already used and omitted" in (m.get("content") or "") for m in last)
    # (with the adaptive reply reserve and the 0.90/0.70 trim marks the turn's own masked results fit the budget:
    # the block trim cuts the earlier chat instead of the oldest tool results)
    # (the session index of the virtual context may quote the start of a trimmed request: it is not the message)
    assert not any("Earlier question 0" in (m.get("content") or "") for m in last
                   if not (m.get("content") or "").startswith("[Session index"))

    # (1) prefix extension between steps, except at rare block boundaries
    boundaries = boundaries_of(requests)
    assert 1 <= len(boundaries) <= len(requests) // (KEEP_RECENT_TOOL_OUTPUTS // 2)
    gaps = [b - a for a, b in zip([0] + boundaries, boundaries)]
    assert min(gaps) >= KEEP_RECENT_TOOL_OUTPUTS // 2, (boundaries, gaps)
    # The system prompt and the tools never change within the turn
    assert len({r["messages"][0]["content"] for r in requests}) == 1
    assert all(r["tools"] == requests[0]["tools"] for r in requests)

    # (4) num_ctx constant across the steps
    assert {r["options"]["num_ctx"] for r in requests} == {requests[0]["options"]["num_ctx"]}


def test_old_one_by_one_masking_would_break_every_step():
    """Reference: the block policy changes the window far less often than one masking per new result."""
    history, state = [], WindowState()
    changes, previous = 0, None
    for index in range(40):
        seq = 2 * index + 1
        history.append(({"seq": seq, "role": "assistant", "content": "", "tool_calls": [{"name": "t"}]},
                        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "t", "arguments": {}}}]}))
        content = f"result {index} " + "y" * 2000
        history.append(({"seq": seq + 1, "role": "tool", "content": content, "tool_name": "t"},
                        {"role": "tool", "content": content, "tool_name": "t"}))
        window = [m for _, m in plan_window(list(history), 10 ** 6, state)]
        if previous is not None and window[:len(previous)] != previous:
            changes += 1
        previous = window
    # One masking block every KEEP_RECENT_TOOL_OUTPUTS results instead of one change per result
    assert changes <= 40 // KEEP_RECENT_TOOL_OUTPUTS
    assert sum(1 for m in previous if m["role"] == "tool" and "omitted" not in m["content"]) <= 2 * KEEP_RECENT_TOOL_OUTPUTS


def test_window_always_fits_the_budget_with_any_sizes():
    import random

    rng = random.Random(3)                                   # its own generator: the global one is left untouched
    state, history = WindowState(), []
    for seq in range(1, 300):
        role = rng.choice(["user", "assistant", "tool", "tool"])
        content = "z" * rng.randint(10, 9000)
        message = {"role": role, "content": content}
        history.append(({"seq": seq, "role": role, "content": content, "tool_name": "t"}, message))
        budget = rng.choice([6000, 6100, 6400])          # the budget jitters a little from step to step
        window = plan_window(list(history), budget, state)
        costs = [estimate_tokens(m) for _, m in window]
        assert sum(costs) <= budget or len(window) == 1
        assert window


def test_a_large_past_turn_note_alone_does_not_force_a_compaction():
    """
    A turn note with an instruction pack (~900 tokens, above TURN_NOTES_MAX_SHARE of a small budget) stays rendered
    byte-identical in the next turn while the window has room; the notes go only once the room is needed.
    """
    from engine.llm.context.context_builder import TRIM_TARGET, TURN_NOTES_MAX_SHARE, estimate_text_tokens, with_turn_note

    budget = 3650
    pack_note = "## Specialised instructions for this job: python\n" + "Run pytest with node ids. " * 130
    assert estimate_text_tokens(pack_note) > TURN_NOTES_MAX_SHARE * budget

    def user(seq, text, note):
        return ({"seq": seq, "role": "user", "content": text, "turn_note": note}, {"role": "user", "content": text})

    def reply(seq, text):
        return ({"seq": seq, "role": "assistant", "content": text}, {"role": "assistant", "content": text})

    state = WindowState()
    history = [user(1, "Add safe_div to calc.py", pack_note), reply(2, "Done.")]
    first = [m for _, m in plan_window(list(history), budget, state, turn_start=True)]
    assert first[0]["content"] == with_turn_note("Add safe_div to calc.py", pack_note)
    history += [user(3, "Same for utils.py", "## Time orientation\n- now"), reply(4, "Done too.")]
    second = [m for _, m in plan_window(list(history), budget, state, turn_start=True)]
    assert second[:len(first)] == first and state.compactions == 1 and state.note_frontier == 0
    # The window grows above TRIM_TARGET: now the old note goes (one compaction), the latest note stays
    used = sum(estimate_tokens(m) for m in second)
    filler = "The helper returns None for a zero divisor. "
    while estimate_text_tokens(filler) < (TRIM_TARGET + 0.1) * budget - used:     # between TRIM_TARGET and high water
        filler += "The helper returns None for a zero divisor. "
    history += [user(5, "Explain the change", "## Time orientation\n- later"), reply(6, filler)]
    third = [m for _, m in plan_window(list(history), budget, state, turn_start=True)]
    assert state.compactions == 2 and state.note_frontier == 3 and state.trims == 0   # only the latest note stays
    assert all(pack_note not in m["content"] for m in third)


# --------------------------------------------------------------------------- #
# 3: the turn note does not change the earlier turns
# --------------------------------------------------------------------------- #

def test_turn_note_does_not_alter_earlier_turns(harness):
    h = harness
    asyncio.run(run_turn(h, "First request: read two files.", tool_steps=2, turn_index=1))
    first_turn_last = h.fake.requests[-1]["messages"]
    count = len(h.fake.requests)
    asyncio.run(run_turn(h, "Second request: read one more file.", tool_steps=1, turn_index=2))
    second_turn_first = h.fake.requests[count]["messages"]

    # The next turn starts with exactly what the previous turn sent (plus the final answer and the new request)
    assert is_extension(first_turn_last, second_turn_first)
    first_user = next(m for m in second_turn_first if m["role"] == "user" and "First request" in m["content"])
    second_user = next(m for m in second_turn_first if m["role"] == "user" and "Second request" in m["content"])
    assert "[Context of turn 1]" in first_user["content"] and "[Context of turn 2]" not in first_user["content"]
    assert "[Context of turn 2]" in second_user["content"]
    # Inside the second turn too, every step extends the previous one
    assert boundaries_of(h.fake.requests[count:]) == []


def test_turn_note_survives_a_new_transcript_and_engine_restart(harness):
    """The note is saved with the message: a new transcript (e.g. after a restart) renders the same text."""
    from engine.agents.runs.transcripts import PersistentTranscript

    h = harness
    asyncio.run(run_turn(h, "Request with a note.", tool_steps=1, turn_index=7))
    sent = h.fake.requests[-1]["messages"]
    h.services.context_builder = ContextBuilder(NUM_CTX)                   # block decisions lost too
    rebuilt = asyncio.run(PersistentTranscript(h.services, h.conversation_id).build_messages(
        sent[0]["content"], model_info(), NUM_CTX))
    assert [m["content"] for m in rebuilt[:len(sent)]] == [m["content"] for m in sent]


def test_ephemeral_transcript_keeps_the_note_on_the_task():
    from engine.agents.runs.transcripts import EphemeralTranscript

    transcript = EphemeralTranscript("the task", 16384)
    transcript.set_turn_note("note of the run")
    model = model_info()
    first = asyncio.run(transcript.build_messages("system", model, 16384))
    transcript.add_assistant("", "", [{"name": "t", "arguments": {}}], "m", "1")
    transcript.add_tool_result({"name": "t"}, "out", [])
    transcript.add_user_note("one more thing")
    second = asyncio.run(transcript.build_messages("system", model, 16384))
    assert "note of the run" in first[1]["content"] and is_extension(first, second)
    assert "note of the run" not in second[-1]["content"]


# --------------------------------------------------------------------------- #
# Side questions of the verifiers (A7)
# --------------------------------------------------------------------------- #

def test_verifier_question_extends_the_conversation(harness):
    from engine.agents.specialists.result_verifier import ResultVerifier

    h = harness
    loop, final = asyncio.run(run_turn(h, "Do a complex task.", tool_steps=2, turn_index=1))
    last_step = h.fake.requests[-1]
    report = asyncio.run(ResultVerifier(h.fake, "coder:30b").verify("Do a complex task.", final, loop.tool_log,
                                                                      loop.produced_files, ask=loop.side_query))
    assert report.ok
    side = h.fake.side_requests[-1]
    assert is_extension(last_step["messages"], side["messages"])
    assert side["messages"][-2] == {"role": "assistant", "content": final}
    assert "quality reviewer" in side["messages"][-1]["content"]
    assert side["tools"] == last_step["tools"] and side["options"]["num_ctx"] == last_step["options"]["num_ctx"]


def test_verifier_without_loop_keeps_the_old_call():
    from engine.agents.specialists.result_verifier import ResultVerifier

    fake = FakeOllama(0)
    report = asyncio.run(ResultVerifier(fake, "small").verify("request", "answer", [("t", True)], []))
    assert report.ok and "USER REQUEST" in fake.side_requests[0]["messages"][0]["content"]


# --------------------------------------------------------------------------- #
# Memory planner (C2, C3)
# --------------------------------------------------------------------------- #

class PsClient:
    def __init__(self, running):
        self.running = running

    async def list_running(self):
        return self.running


def planner_with(running, num_ctx=16384) -> MemoryPlanner:
    planner = MemoryPlanner(PsClient(running), num_ctx)

    async def no_gpu():
        return GpuMemory()

    planner.gpu = no_gpu
    return planner


def test_planner_adopts_the_context_of_an_already_loaded_model():
    model = ModelInfo(name="big", capabilities=["tools"], context_length=131072)
    planner = planner_with([{"name": "big", "context_length": 32768}])
    # After a restart of the engine: no decision yet, the model is loaded with 32768 -> kept (no reload)
    assert asyncio.run(planner.options_for(model, 16384, min_ctx=20480))["num_ctx"] == 32768
    assert asyncio.run(planner.options_for(model, 16384))["num_ctx"] == 32768


def test_planner_keeps_the_context_while_loaded_and_grows_in_one_big_jump():
    model = ModelInfo(name="m", capabilities=["tools"], context_length=131072)
    running: list[dict] = []
    planner = planner_with(running)
    first = asyncio.run(planner.options_for(model, 16384, min_ctx=12288))["num_ctx"]
    assert first == 16384
    running.append({"name": "m", "context_length": first})
    planner._running_cache = None
    # The prompt grows a little: same context (no reload)
    for min_ctx in (8192, 12288, 16384):
        assert asyncio.run(planner.options_for(model, 16384, min_ctx=min_ctx))["num_ctx"] == first
    # It really does not fit any more: one big jump, not +4096
    grown = asyncio.run(planner.options_for(model, 16384, min_ctx=20480))["num_ctx"]
    assert grown >= int(first * 1.5) and grown % 4096 == 0
    running[0]["context_length"] = grown
    planner._running_cache = None
    assert asyncio.run(planner.options_for(model, 16384, min_ctx=24576))["num_ctx"] == grown


def test_planner_fresh_decision_has_headroom_and_respects_the_model_limit():
    planner = planner_with([])
    model = ModelInfo(name="m", capabilities=["tools"], context_length=131072)
    # Plenty of room: the configured context, as before
    assert asyncio.run(planner.options_for(model, 32768, min_ctx=12288))["num_ctx"] == 32768
    # Prompt close to the configured context: headroom above what is indispensable
    assert asyncio.run(planner.options_for(model, 16384, min_ctx=16384))["num_ctx"] >= 20480
    small = ModelInfo(name="s", capabilities=["tools"], context_length=8192)
    assert asyncio.run(planner.options_for(small, 8192, min_ctx=20000))["num_ctx"] == 8192


# --------------------------------------------------------------------------- #
# Sticky tool list (A6)
# --------------------------------------------------------------------------- #

def test_sticky_tools_change_only_for_essential_tools():
    from engine.agents.tool_choice.tool_selector import ToolSelector

    selector = ToolSelector(SimpleNamespace(all=lambda: []), None, "embed")
    first = selector._sticky_selection("c", ["a", "b", "sem1"], essential={"a", "b"})
    assert first == ["a", "b", "sem1"]
    # Only a new semantic suggestion: the list stays identical (same tool block, cache kept)
    assert selector._sticky_selection("c", ["a", "b", "sem2"], essential={"a", "b"}) == first
    # A keyword match (essential): appended at the end, together with the suggestions
    assert selector._sticky_selection("c", ["a", "b", "mail", "sem2"], essential={"a", "b", "mail"}) == \
        ["a", "b", "sem1", "mail", "sem2"]
    # Without the information on what is essential: the old behaviour (append everything)
    assert selector._sticky_selection("d", ["a"]) == ["a"]
    assert selector._sticky_selection("d", ["a", "x"]) == ["a", "x"]


# --------------------------------------------------------------------------- #
# Image cache (E2)
# --------------------------------------------------------------------------- #

def test_encoded_images_are_cached_until_the_file_changes(tmp_path, monkeypatch):
    from pathlib import Path

    from engine.llm.context import context_builder

    image = tmp_path / "a.png"
    image.write_bytes(b"one")
    reads = []
    original = Path.read_bytes

    def counting(self):
        reads.append(self)
        return original(self)

    monkeypatch.setattr(Path, "read_bytes", counting)
    first = context_builder.encode_image(str(image))
    assert context_builder.encode_image(str(image)) == first and len(reads) == 1
    image.write_bytes(b"two, longer")
    assert context_builder.encode_image(str(image)) != first and len(reads) == 2
    assert context_builder.encode_image(str(tmp_path / "missing.png")) is None
