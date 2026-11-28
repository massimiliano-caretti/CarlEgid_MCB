"""
The cost of a turn's final checks (engine/agents/runs/turn_cost.py): the calls, seconds and tokens after a withdrawn
answer go to the check that withdrew it, a second check takes over from its own mark, a fallback is counted on the
check that fired again, the final answer is compared with the withdrawn one, and close() adds the GPU share and the
outcome to the run record. Measurement only: no check behaves differently.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.loop import final_rewrites
from engine.agents.runs import turn_cost
from engine.agents.runs.turn_cost import TurnCost


def call(wall: float, prompt: int = 100, produced: int = 10, num_ctx: int = 32768, kind: str = "step") -> dict:
    return {"kind": kind, "wall_s": wall, "prompt_eval_count": prompt, "eval_count": produced, "num_ctx": num_ctx,
            "durations_ns": {"eval_duration": wall * 0.5e9}}


def clocked() -> tuple[TurnCost, list[float]]:
    now = [100.0]
    return TurnCost(clock=lambda: now[0]), now


def test_the_calls_after_a_withdrawal_are_the_checks_cost():
    cost, now = clocked()
    now[0] = 110.0
    cost.on_trace_call(call(10.0))                         # the first answer: no check yet
    cost.mark("non_words", "una risposta con una parola sbagliata")
    now[0] = 118.0
    cost.on_trace_call(call(8.0, prompt=200, produced=20))
    now[0] = 120.0
    summary = cost.summary("una risposta con una parola giusta")
    entry = summary["checks"]["non_words"]
    assert entry["fired"] == 1 and entry["calls"] == 1 and entry["model_s"] == 8.0 and entry["tokens"] == 220
    assert entry["wall_s"] == 10.0 and entry["fallback"] == 0
    assert 0.7 < entry["same_as_draft"] < 1.0
    assert summary["calls"] == 2 and summary["extra_calls"] == 1 and summary["extra_wall_s"] == 10.0
    assert summary["seconds"] == 20.0 and summary["num_ctx_max"] == 32768 and summary["tokens_per_s"] == 3.33


def test_a_second_check_takes_over_and_a_fallback_counts_on_the_open_check():
    cost, now = clocked()
    cost.mark("language")
    now[0] = 105.0
    cost.on_trace_call(call(5.0))
    cost.mark("citations")
    now[0] = 109.0
    cost.on_trace_call(call(4.0))
    cost.fallback()                                        # the rewrite was a fragment: the open check's
    cost.fallback("language")
    summary = cost.summary()
    assert summary["checks"]["language"]["wall_s"] == 5.0 and summary["checks"]["language"]["fallback"] == 1
    assert summary["checks"]["citations"]["wall_s"] == 4.0 and summary["checks"]["citations"]["fallback"] == 1
    assert summary["checks"]["language"]["same_as_draft"] is None     # no texts: nothing compared


def test_trace_events_mark_the_echo_the_self_claim_review_and_the_context_growth():
    cost, _ = clocked()
    cost.on_trace_event("echo", "final answer repeated the previous one: rewritten", True, {})
    cost.on_trace_event("self_claim", "regenerated: body_state", True, {})
    cost.on_trace_event("self_claim", "stripped: body_state", True, {})
    cost.on_trace_event("context_grown", "32768 -> 65536 tokens", False, {})
    cost.on_trace_event("compaction", "summary", False, {})
    summary = cost.summary()
    assert set(summary["checks"]) == {"echo", "self_claim"} and summary["checks"]["self_claim"]["fallback"] == 1
    assert summary["context_grown"] == 1 and summary["compactions"] == 1


def test_check_names_and_overlap():
    assert turn_cost.check_name("_named_noted") == "named" and turn_cost.check_name("_nudge_used") == "nudge"
    assert turn_cost.check_name("verification_fix") == "verification_fix"
    assert turn_cost.overlap("a b c", "a b c") == 1.0 and turn_cost.overlap("a b", "c d") == 0.0
    assert turn_cost.overlap("", "a") is None


def test_the_loop_side_is_a_no_op_without_an_observer():
    loop = SimpleNamespace()
    turn_cost.mark(loop, "_named_noted")
    turn_cost.fallback(loop, "named")
    assert not hasattr(loop, "turn_cost")


def test_a_withdrawn_answer_marks_its_check_and_the_note_is_unchanged():
    notes, events = [], []
    loop = SimpleNamespace(_reviewed_text="la bozza ritirata", add_note=notes.append,
                           _trace=SimpleNamespace(event=lambda *a, **k: events.append(a)),
                           _config=SimpleNamespace(stream_to_user=False), _services=None)
    loop.turn_cost = TurnCost()
    assert asyncio.run(final_rewrites._withdrawn(loop, "m1", "Fix it.", "_named_noted", "reason"))
    plain = SimpleNamespace(**{**vars(loop), "turn_cost": None})
    plain.add_note = (other := []).append
    asyncio.run(final_rewrites._withdrawn(plain, "m1", "Fix it.", "_named_noted", "reason"))
    assert notes == other and loop._named_noted                       # the same note with or without the measure
    assert loop.turn_cost.checks["named"]["fired"] == 1 and loop.turn_cost.checks["named"]["drafts"] == [
        "la bozza ritirata"]
    loop.turn_cost = TurnCost()
    asyncio.run(final_rewrites._withdrawn(loop, "m1", "Fix it.", "_gate_noted", "reason", "own_deeds"))
    assert list(loop.turn_cost.checks) == ["own_deeds"]


class Recorder:
    def __init__(self):
        self.parts = {}

    def set_part(self, part, value):
        self.parts[part] = value


def test_close_records_the_summary_with_the_gpu_share_and_the_outcome():
    class Residency:
        async def loaded(self):
            return [SimpleNamespace(name="m", size=1000, size_vram=250)]

    loop = SimpleNamespace(stop_reason="", last_test_ok=True, tests_after_last_edit=True,
                           _config=SimpleNamespace(coding=True), _reviewed_text="")
    loop.turn_cost = TurnCost()
    loop.turn_cost.on_trace_call(call(2.0))
    recorder = Recorder()
    turn = SimpleNamespace(loop=loop, recorder=recorder, model=SimpleNamespace(name="m"), residency=Residency(),
                           run_status="finished", final_text="done",
                           services=SimpleNamespace(settings=SimpleNamespace(
                               performance=SimpleNamespace(grow_before_compaction=True))))
    summary = asyncio.run(turn_cost.close(turn))
    assert recorder.parts[turn_cost.PART] is summary
    assert summary["gpu_share"] == 0.25 and summary["grow_before_compaction"] is True and summary["model"] == "m"
    assert summary["outcome"] == {"status": "finished", "coding": True, "tests_ok": True,
                                  "tests_after_last_edit": True, "stop_reason": ""}


def test_close_without_a_residency_or_observer():
    loop = SimpleNamespace(stop_reason="step_limit", _config=SimpleNamespace(coding=False))
    assert asyncio.run(turn_cost.close(SimpleNamespace(loop=loop, recorder=Recorder()))) is None
    loop.turn_cost = TurnCost()
    summary = asyncio.run(turn_cost.close(SimpleNamespace(loop=loop, recorder=Recorder(), residency=None)))
    assert summary["gpu_share"] is None and summary["outcome"]["status"] == "step_limit"
