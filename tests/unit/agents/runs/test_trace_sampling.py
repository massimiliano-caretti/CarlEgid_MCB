"""A representative trace sample (I219-17): one problem-free turn in N written, each file saying why."""

from __future__ import annotations

import json

from engine.agents.runs.turn_trace import TurnTrace
from scripts.bench import trace_stats


def _turn(root, mode="errors", every=0, problem=False):
    trace = TurnTrace(root, "chat", mode, sample_every=every)
    trace.record_call(kind="step", model="m", options={"num_ctx": 4096}, messages=[{"role": "user", "content": "x"}],
                      tools=None, final={"prompt_eval_duration": 2e9, "eval_duration": 1e9, "load_duration": 1e9},
                      first_token_s=2.0, wall_s=3.0)
    if problem:
        trace.event("slow_first_token", "slow")
    return trace, trace.flush()


def test_a_sampled_turn_is_written_with_its_reason(tmp_path):
    trace, path = _turn(tmp_path, every=1)
    assert trace.sampled and path is not None
    head = json.loads(path.read_text().splitlines()[0])
    assert {k: head[k] for k in ("type", "reason", "every")} == {"type": "sample", "reason": "sampled", "every": 1}
    assert head["time"] > 0                                  # the Run page places a trace by its first record's time
    _, problem = _turn(tmp_path, every=0, problem=True)
    assert json.loads(problem.read_text().splitlines()[0])["reason"] == "problem"
    assert _turn(tmp_path, every=0)[1] is None                         # errors mode, no problem, no sample: as before


def test_the_sample_is_about_one_in_n():
    hits = sum(TurnTrace(None, "c", "errors", sample_every=10).sampled for _ in range(4000))
    assert 300 < hits < 500


def test_the_statistics_keep_the_groups_apart(tmp_path):
    for _ in range(3):
        _turn(tmp_path, every=1)
    _turn(tmp_path, problem=True)
    groups = {name: trace_stats.summary(group) for name, group in trace_stats.collect(tmp_path, 0).items()}
    assert groups["sampled"]["turns"] == 3 and groups["problem"]["turns"] == 1
    assert groups["sampled"]["share_prefill"] == 0.5 and groups["sampled"]["first_token_s"]["p50"] == 2.0
