"""
Heavy mode: the judge reads every candidate in one request, so the number of candidates is capped by the room the
turn's context window (num_ctx) leaves after the conversation and the judge's answer; written candidates that would
not fit are dropped before the judge. Without a known window (or with room enough) nothing changes.
"""

from __future__ import annotations

import asyncio

from engine.agents.strategy.heavy_mode import (HeavyMode, answer_budget, context_room, fit_written, fitting_candidates,
                                      judge_reply_tokens)
from tests.unit.tools.files.test_research_extras import FakeModel, collect_events

QUESTION = [{"role": "user", "content": "q"}]


def test_room_and_fitting_counts():
    budget = answer_budget("word " * 400)
    assert context_room("m", QUESTION, None, {}, budget, False) is None              # unknown window: no cap
    room = context_room("m", QUESTION, None, {"num_ctx": 8192}, budget, False)
    assert 0 < room < 8192 - judge_reply_tokens(budget, False)
    assert fitting_candidates(room, budget) == room // budget
    assert fitting_candidates(None, budget) is None


def test_written_candidates_beyond_the_room_are_dropped():
    candidates = ["a " * 100, "b " * 100, "c " * 2000]
    assert fit_written(candidates, None, "m") == candidates
    assert fit_written(candidates, 300, "m") == candidates[:2]


def test_small_window_caps_the_candidates():
    model = FakeModel(["Second.", "Third.", "Judged."])
    events, emit = collect_events()
    first = "word " * 400
    budget = answer_budget(first)
    fixed = 10_000 - context_room("m", QUESTION, None, {"num_ctx": 10_000}, budget, False)
    window = fixed + 3 * budget + budget // 2                  # room for 3 candidates and a half
    heavy = HeavyMode(model.chat_stream, "m", emit, None, requested=6, max_seconds=10_000)
    result = asyncio.run(heavy.run(QUESTION, {"num_ctx": window}, None, False, first))
    assert heavy.plan.candidates == 3 and "context window holds no more" in heavy.plan.notice
    assert result is not None and len(result.candidates) == 3
    judge_prompt = model.calls[-1]["messages"][-1]["content"]
    assert "### Candidate 3" in judge_prompt and "### Candidate 4" not in judge_prompt


def test_no_room_skips_heavy_mode():
    model = FakeModel([])
    events, emit = collect_events()
    heavy = HeavyMode(model.chat_stream, "m", emit, None, requested=3, max_seconds=10_000)
    assert asyncio.run(heavy.run(QUESTION, {"num_ctx": 2048}, None, False, "word " * 400)) is None
    assert heavy.plan.candidates == 0 and "no room to compare" in heavy.plan.notice
    assert model.calls == []


def test_large_window_unchanged():
    model = FakeModel(["Second.", "Third.", "Judged."])
    events, emit = collect_events()
    heavy = HeavyMode(model.chat_stream, "m", emit, None, requested=3, max_seconds=10_000)
    result = asyncio.run(heavy.run(QUESTION, {"num_ctx": 65536}, None, False, "First answer."))
    assert heavy.plan.candidates == 3 and heavy.plan.notice == ""
    assert result.text == "Judged." and len(result.candidates) == 3


def test_a_judge_stream_that_breaks_closes_its_message():
    # Review 2026-10-29: the half-streamed judge answer was left open (message_start without message_end)
    model = FakeModel(["Second.", "Third."])
    events, emit = collect_events()

    def chat_stream(name, messages, **kwargs):
        if "### Candidate" not in messages[-1]["content"]:
            return model.chat_stream(name, messages, **kwargs)

        async def broken():
            yield {"message": {"content": "Half of the jud"}}
            raise ConnectionError("backend gone")
        return broken()
    heavy = HeavyMode(chat_stream, "m", emit, None, requested=3, max_seconds=10_000)
    try:
        asyncio.run(heavy.run(QUESTION, {"num_ctx": 65536}, None, False, "First answer."))
    except ConnectionError:
        pass
    else:
        raise AssertionError("the failure reaches the caller, which keeps the first answer")
    types = [event.type for event in events]
    assert "message_start" in types and types[-1] == "message_end"
    assert types.index("message_start") < len(types) - 1
