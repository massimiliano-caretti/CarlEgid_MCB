"""
Two of the fixes of the 2026-12-24 coding failure analysis (docs/research/2026-12-24-coding-failure-analysis.md), both
off by default:

  - agent.think_budget_carry (engine/agents/loop/think_carry.py): a step stopped by the thinking budget is asked again
    with the END of its reasoning as a kept note; after think_budget_carry_stops stops the turn's steps think no more;
    off: the retry's request is exactly as before and nothing is counted
  - agent.cut_call_note (engine/agents/loop/cut_call.py): an answer cut at the output limit whose tokens went into a
    tool call the server kept back (v2/13: 6,019 tokens, 151 characters of text) goes the way of a cut call, with a
    note naming the limit and the piece size that fits the next step's cap; prose cut short, a full context and the
    setting off keep the old path
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.loop import cut_call, think_carry, thinking_budget
from engine.llm.catalogue.model_registry import ModelInfo

SMALL = ModelInfo(name="qwen3.5:9b", capabilities=["tools"], context_length=8192)
LARGE = ModelInfo(name="qwen3-coder:30b", capabilities=["tools"], context_length=8192)
REASONING = ("First I read the ledger. The reserve method keys reservations by sku only. " * 30
             + "So the second order overwrites the first one: the fix is to key them by order id and sku.")


class Trace:
    def __init__(self):
        self.events = []

    def event(self, kind, text, **fields):
        self.events.append((kind, text))


def _loop(mode="on", model=SMALL, coding=True, notes=True, **agent):
    settings = SimpleNamespace(agent=SimpleNamespace(think_budget_carry=mode, cut_call_note=mode,
                                                     coding_thinking_budget="auto", **agent))
    kept = []
    loop = SimpleNamespace(_config=SimpleNamespace(coding=coding, model=model), _services=SimpleNamespace(settings=settings),
                           _trace=Trace(), _tools=["read_file"], kept=kept,
                           _transcript=SimpleNamespace(add_step_note=kept.append) if notes else SimpleNamespace())
    loop._persist_note = kept.append
    return loop


# --------------------------------------------------------------------------- #
# think_budget_carry
# --------------------------------------------------------------------------- #

def test_the_tail_starts_at_a_sentence_and_keeps_the_conclusion():
    carried = think_carry.tail(REASONING, 300)
    assert len(carried) <= 300 and carried.endswith("key them by order id and sku.")
    assert carried[0].isupper()                                        # from a sentence start, not mid-word
    assert think_carry.tail("short", 300) == "short"


def test_off_changes_nothing_and_counts_nothing():
    loop, messages = _loop(mode="off"), [{"role": "user", "content": "fix it"}]
    assert not think_carry.before_retry(loop, SimpleNamespace(thinking=REASONING), messages)
    assert messages == [{"role": "user", "content": "fix it"}] and not loop.kept
    assert not hasattr(loop, "_think_budget_stops") and not think_carry.spent(loop)
    auto_large = _loop(mode="auto", model=LARGE)                        # auto: small models only
    assert not think_carry.wanted(auto_large) and think_carry.wanted(_loop(mode="auto"))
    assert not think_carry.wanted(_loop(coding=False))


def test_the_retry_gets_the_reasoning_kept_as_a_step_note():
    loop, messages = _loop(think_budget_carry_chars=400), [{"role": "tool", "content": "1 failed"}]
    assert think_carry.before_retry(loop, SimpleNamespace(thinking=REASONING), messages)
    note = messages[-1]["content"]
    assert messages[-1]["role"] == "user" and loop.kept == [note]      # kept: the next request extends this one
    assert note.startswith("[Your reasoning so far") and "key them by order id and sku." in note
    assert len(note) < 400 + len(think_carry.NOTE)
    assert loop._trace.events[-1][0] == "think_carry" and loop._think_budget_stops == 1
    nothing, short = _loop(), []                                       # no reasoning worth carrying: counted, no note
    assert not think_carry.before_retry(nothing, SimpleNamespace(thinking="Hmm."), short) and not short
    assert nothing._think_budget_stops == 1
    dropped = _loop(notes=False)                                      # a note that could not be kept is not sent
    assert not think_carry.before_retry(dropped, SimpleNamespace(thinking=REASONING), [])


def test_after_call_carries_the_reasoning_into_the_retry():
    loop, sent = _loop(), []

    async def restart(message_id):
        return message_id + "-2"

    async def call(messages, message_id, options):
        sent.append(list(messages))
        return SimpleNamespace(done_reason="stop", content="acted"), message_id

    loop._restart_segment, loop._call_model_parsed = restart, call
    over = SimpleNamespace(done_reason=thinking_budget.OVER_BUDGET, thinking=REASONING)
    turn, _ = asyncio.run(thinking_budget.after_call(loop, over, [{"role": "tool", "content": "x"}], "m1", {}))
    assert turn.content == "acted" and len(sent[0]) == 2 and "order id and sku" in sent[0][-1]["content"]


def test_after_the_second_stop_the_turns_steps_think_no_more():
    from engine.agents.loop.adaptive_thinking import ThinkDecision
    from engine.agents.loop.thinking import ThinkingMixin

    loop = _loop(think_budget_carry_stops=2)
    for _ in range(2):
        assert not think_carry.spent(loop)
        think_carry.before_retry(loop, SimpleNamespace(thinking=REASONING), [])
    assert think_carry.spent(loop)
    assert not think_carry.spent(_loop(think_budget_carry_stops=0))

    class Probe(ThinkingMixin):
        def __init__(self, inner):
            self.__dict__.update(vars(inner))
            self.attempts, self.tool_log, self._think_log_mark, self._think_resets_seen = None, [], 0, 0
            self._think_prev_calls, self._steps_without_progress, self._think_quick_streak = True, 1, 0
            self.think_decisions = []

        def _think_mode(self):
            return "adaptive"

    probe = Probe(loop)
    import engine.agents.loop.adaptive_thinking as adaptive
    original = adaptive.decide
    adaptive.decide = lambda mode, outcome: ThinkDecision(True, "no progress in the last steps", mode)
    try:
        probe._decide_think(first_step=False)
    finally:
        adaptive.decide = original
    assert probe._think_decision.think is False and "too often" in probe._think_decision.reason


# --------------------------------------------------------------------------- #
# cut_call_note
# --------------------------------------------------------------------------- #

def _cut(eval_count=6019, content="I'll now write a comprehensive pytest suite." * 3, thinking="", prompt=8772, **more):
    return SimpleNamespace(done_reason="length", tool_calls=[], unparsed_calls=0, call_failed=False,
                           eval_count=eval_count, content=content, thinking=thinking, prompt_eval_count=prompt, **more)


def test_a_call_kept_back_by_the_server_is_told_apart_from_prose_cut_short():
    loop, options = _loop(), {"num_ctx": 32768, "num_predict": 6019}
    assert cut_call.hidden(loop, _cut(), options)                                       # v2/13 prefix, call 2
    assert cut_call.hidden(loop, _cut(eval_count=2390, content="", thinking="x" * 451), options)   # its retry
    assert not cut_call.hidden(loop, _cut(eval_count=1024, content="x" * 1276, thinking="y" * 2649), options)  # prose
    assert not cut_call.hidden(loop, _cut(eval_count=300, content=""), options)        # too short to be a long call
    assert not cut_call.hidden(loop, _cut(prompt=30000), options)                       # the context was full
    assert not cut_call.hidden(loop, SimpleNamespace(**{**vars(_cut()), "done_reason": "stop"}), options)
    assert not cut_call.hidden(loop, SimpleNamespace(**{**vars(_cut()), "unparsed_calls": 1}), options)
    assert not cut_call.hidden(_loop(mode="off"), _cut(), options)                     # off: the old path
    assert not cut_call.hidden(_loop(mode="auto", model=LARGE), _cut(), options)


def test_the_note_names_the_limit_and_a_piece_that_fits_the_next_cap(monkeypatch):
    loop = _loop()
    note = cut_call.note(loop, _cut(), {"num_predict": 6019})
    assert "output limit (6019 tokens)" in note and "NOT executed" in note and "about 3009 tokens" in note
    assert loop._trace.events[-1][0] == "cut_call"
    from engine.agents.loop import step_output_cap
    monkeypatch.setattr(step_output_cap, "enabled", lambda loop: True)
    monkeypatch.setattr(step_output_cap, "deadline_left", lambda loop: 112.0)
    monkeypatch.setattr(step_output_cap, "writing_speed", lambda loop: 35.7)
    loop._services.settings.agent.step_output_time_share = 0.6
    note = cut_call.note(loop, _cut(), {"num_predict": 6019})                         # next cap 2,399: pieces of 1,199
    assert "about 1199 tokens (about 99 lines)" in note
    assert cut_call.note(_loop(mode="off"), _cut(), {}) == ""


def test_the_loop_rejects_a_hidden_cut_call_with_the_note(services):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop, ModelTurn
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation()
    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit)
    services.settings.agent.cut_call_note = "on"

    async def prompt():
        return "system"

    loop = AgentLoop(services, AgentConfig(model=SMALL, tools=[], coding=True), EphemeralTranscript("task", 4096),
                     context, prompt)
    turn = ModelTurn(content="Writing the tests now.", done_reason="length", eval_count=4004, prompt_eval_count=9000)
    asyncio.run(loop._reject_truncated_calls(turn, {"num_ctx": 32768, "num_predict": 4004}))
    assert loop._pending_notes[-1].startswith("[System note] ERROR: your last answer reached this step's output limit")
    services.settings.agent.cut_call_note = "off"
    asyncio.run(loop._reject_truncated_calls(turn, {"num_ctx": 32768, "num_predict": 4004}))
    assert loop._pending_notes[-1] == "[System note] ERROR: your previous tool call was cut off by the output length " \
        "limit and was NOT executed: repeat it with smaller arguments (e.g. edit in smaller pieces)."
