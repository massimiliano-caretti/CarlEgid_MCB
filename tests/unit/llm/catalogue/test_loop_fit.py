"""
Fit of a model for the open agent loop (engine/llm/catalogue/model_card.py loop_fit) and the agentless auto rule that
reads it (engine/coding/strategies/agentless.py wanted, agent.agentless_mode: auto, agent.agentless_measured):

  - nothing measured: the size decides (small and at most 5B = safe mode, anything larger = the loop);
  - measured: the tool-call reliability (engine/llm/catalogue/tool_reliability.py) and the failure rate of the
    search/replace edits (engine/coding/assist/edit_format.py) decide, whatever the size: a small model measured fine
    stays in the loop, a medium model measured weak gets the safe mode; each statistic counts only with enough samples;
  - agent.agentless_measured: false = the size class alone (today's rule); a reader failure = unmeasured;
  - the 30B MoE coder (dense-equivalent ~15.7B) is "medium" with the default threshold 14: no safe mode by size.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.agents.strategy import strategy_budget as S
from engine.coding.assist.edit_format import DEFAULT_MIN_SAMPLES, stats_for
from engine.coding.assist.model_profile import MEDIUM, SMALL
from engine.coding.strategies import agentless as A
from engine.llm.catalogue import model_card as C
from engine.llm.catalogue import tool_reliability as R
from engine.llm.catalogue.model_registry import ModelInfo

MACHINE = "test-machine"
BUG = "Fix the bug: tests/test_calc.py::test_add fails with AssertionError"


@pytest.fixture(autouse=True)
def this_machine(monkeypatch):
    """The machine key of the samples: another test of the process may have probed the real one already."""
    monkeypatch.setattr("engine.llm.speeds.machine._MACHINE", [MACHINE])


def model(name, size=None):
    return ModelInfo(name=name, capabilities=["tools"], parameter_size=size)


def seed_reliability(services, name, called: int, total: int):
    store = R.store_for(services)
    for index in range(total):
        store.record(name, MACHINE, called=index < called)


def seed_edits(services, name, ok: int, failed: int):
    stats = stats_for(services)
    for _ in range(ok):
        stats.record(name, "edit_file", True)
    for _ in range(failed):
        stats.record(name, "edit_file", False)


def test_nothing_measured_the_size_class_decides(services):
    R.forget_stores()
    small, medium = C.loop_fit(services, model("tiny:4b", "4.0B")), C.loop_fit(services, model("qwen3-coder:30b", "30.5B"))
    assert small.size_class == SMALL and not small.measured and small.safe_mode
    assert medium.size_class == MEDIUM and not medium.measured and not medium.safe_mode   # the 30B MoE: out of "small"
    assert C.loop_fit(services, model("huge:70b", "70.6B")).safe_mode is False


def test_a_9b_of_a_new_installation_works_in_the_loop(services):
    """Its first bug fixes went to the safe mode only because nothing was measured yet: 0 solved of 11 recorded."""
    R.forget_stores()
    nine = C.loop_fit(services, model("qwen3.5:9b", "9.7B"))
    assert nine.size_class == SMALL and not nine.measured and nine.safe_mode is False
    seed_reliability(services, "qwen3.5:9b", called=3, total=12)               # measured weak: the safe mode, whatever its size
    assert C.loop_fit(services, model("qwen3.5:9b", "9.7B")).safe_mode
    services.settings.agent.agentless_measured = False                         # the class alone, as the setting says
    assert C.loop_fit(services, model("other:9b", "9.7B")).safe_mode


def test_measured_statistics_win_over_the_size(services):
    R.forget_stores()
    seed_reliability(services, "tiny:4b", called=16, total=20)                # 80%: reliable at calling tools
    seed_edits(services, "tiny:4b", ok=6, failed=2)                            # 25% failed edits
    fine = C.loop_fit(services, model("tiny:4b", "4.0B"))
    assert fine.measured and not fine.weak and fine.safe_mode is False         # small but measured fine: the loop
    assert fine.reliability == 0.8 and fine.edit_failure == 0.25 and fine.reasons == []

    seed_reliability(services, "narrator:35b", called=3, total=12)             # 25%: narrates instead of calling
    weak = C.loop_fit(services, model("narrator:35b", "35.0B"))
    assert weak.size_class == MEDIUM and weak.measured and weak.weak and weak.safe_mode
    assert weak.reasons and "reliability 25%" in weak.reasons[0]

    seed_reliability(services, "clumsy:7b", called=9, total=10)
    seed_edits(services, "clumsy:7b", ok=3, failed=5)                          # 62% of the search/replace edits failed
    clumsy = C.loop_fit(services, model("clumsy:7b", "7.6B"))
    assert clumsy.weak and clumsy.safe_mode and "edits failed 62%" in clumsy.reasons[0]


def test_enough_samples_only_and_the_thresholds_from_the_settings(services):
    R.forget_stores()
    seed_reliability(services, "few:4b", called=1, total=5)                    # below tool_reliability_min_calls (10)
    seed_edits(services, "few:4b", ok=0, failed=DEFAULT_MIN_SAMPLES - 1)       # below edit_format_min_samples (8)
    few = C.loop_fit(services, model("few:4b", "4.0B"))
    assert not few.measured and few.reliability is None and few.edit_failure is None and few.safe_mode   # size: small
    seed_reliability(services, "border:4b", called=7, total=10)                # 70%
    services.settings.agent.run_model_min_reliability = 0.75
    assert C.loop_fit(services, model("border:4b", "4.0B")).weak
    services.settings.agent.run_model_min_reliability = 0.6
    assert not C.loop_fit(services, model("border:4b", "4.0B")).weak


def test_measured_rule_off_and_reader_failures_fall_back_to_the_size(services, monkeypatch):
    R.forget_stores()
    seed_reliability(services, "tiny:4b", called=16, total=20)
    services.settings.agent.agentless_measured = False
    by_size = C.loop_fit(services, model("tiny:4b", "4.0B"))
    assert not by_size.measured and by_size.safe_mode                          # size alone, as before
    services.settings.agent.agentless_measured = True
    assert C.loop_fit(services, model("tiny:4b", "4.0B")).safe_mode is False

    def broken(*args, **kwargs):
        raise RuntimeError("store unreadable")

    monkeypatch.setattr(R, "tool_call_reliability", broken)
    unmeasured = C.loop_fit(services, model("tiny:4b", "4.0B"))
    assert not unmeasured.measured and unmeasured.safe_mode                    # never raises: the size decides


def test_the_agentless_auto_rule_reads_the_fit(services, tmp_path):
    R.forget_stores()

    def loop_for(name, size, mode="auto"):
        services.settings.agent.agentless_mode = mode
        ctx = SimpleNamespace(project_root=tmp_path, restricted=False, computer_access=True, plan_mode=False, effort="normal")
        return SimpleNamespace(_services=services, _ctx=ctx,
                               _config=SimpleNamespace(coding=True, stream_to_user=True, model=model(name, size)))

    assert A.wanted(loop_for("tiny:4b", "4.0B"), BUG)                          # unmeasured small: safe mode as before
    assert not A.wanted(loop_for("qwen3-coder:30b", "30.5B"), BUG)             # the 30B MoE: medium, unmeasured
    seed_reliability(services, "tiny:4b", called=18, total=20)
    seed_edits(services, "tiny:4b", ok=7, failed=1)
    assert not A.wanted(loop_for("tiny:4b", "4.0B"), BUG)                      # measured fine: the loop
    seed_reliability(services, "qwen3-coder:30b", called=2, total=12)
    assert A.wanted(loop_for("qwen3-coder:30b", "30.5B"), BUG)                 # measured weak: safe mode
    assert A.wanted(loop_for("tiny:4b", "4.0B", "on"), BUG) and not A.wanted(loop_for("tiny:4b", "4.0B", "off"), BUG)
    services.settings.agent.agentless_mode = "auto"
