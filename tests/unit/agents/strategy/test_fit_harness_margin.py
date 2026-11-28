"""
harness auto (engine/agents/strategy/harness_choice.py): a noise margin on the comparison, and later signals amend the outcomes.

  - the rule: lean wins only when its pass rate is higher by a one-sided Fisher exact test at RATE_ALPHA (I220), or
    (rates tied, lean's not lower) its median time is lower by more than one standard error of the difference of the
    medians; a difference inside the noise keeps full; the test's probabilities and the margin are in the evidence;
  - the store: an amended pass becomes a failure and its time is withdrawn; once per run;
  - MULTI-TURN through the real ChatRunner: a coding turn is counted per profile, regenerating it amends the first
    turn, undoing the second turn's changes amends the second one, each exactly once, as the model x task table does.
"""

from __future__ import annotations

import asyncio
import math

from engine.agents.strategy import harness_choice as C

NEEDED = 8


def bucket(ok, failed, times=()):
    return {"ok": ok, "failed": failed, "times": list(times)}


def test_a_small_lead_in_pass_rate_is_noise():
    # 9/10 vs 8/10: P(lean passes 9 or more of the 17 passes, same rate) = 0.5
    choice = C.decide({"bug": {"full": bucket(8, 2), "lean": bucket(9, 1)}}, "bug", NEEDED)
    assert choice.profile == C.FULL and "within the noise" in choice.text
    assert math.isclose(choice.evidence["p_lean_better"], 0.5)
    assert choice.evidence["noise_z"] == C.NOISE_Z


def test_a_clear_lead_in_pass_rate_wins():
    choice = C.decide({"bug": {"full": bucket(4, 6), "lean": bucket(9, 1)}}, "bug", NEEDED)
    assert choice.profile == C.LEAN and "higher pass rate" in choice.text and "Fisher p" in choice.text
    worse = C.decide({"bug": {"full": bucket(9, 1, [500, 520]), "lean": bucket(4, 6, [10, 12])}}, "bug", NEEDED)
    assert worse.profile == C.FULL and "of full" in worse.text           # much faster but clearly worse: full


def test_time_margin_from_the_measured_spread():
    # same rates; lean faster by 40 s but both very spread out: inside the noise
    noisy = C.decide({"bug": {"full": bucket(8, 2, [100, 300, 500, 200, 400]),
                              "lean": bucket(8, 2, [60, 260, 460, 160, 360])}}, "bug", NEEDED)
    assert noisy.profile == C.FULL and "same score within the noise" in noisy.text
    assert noisy.evidence["time_margin_s"] > 40
    # the same 40 s with a tight spread: lean wins
    tight = C.decide({"bug": {"full": bucket(8, 2, [298, 300, 302]), "lean": bucket(8, 2, [258, 260, 262])}},
                     "bug", NEEDED)
    assert tight.profile == C.LEAN and "faster to a verified change" in tight.text
    # a single time per profile tells nothing about the noise: not compared
    single = C.decide({"bug": {"full": bucket(8, 2, [300]), "lean": bucket(8, 2, [100])}}, "bug", NEEDED)
    assert single.profile == C.FULL and single.evidence["time_margin_s"] is None


def test_margin_helpers():
    full, lean = C.score_of(C.FULL, bucket(5, 5)), C.score_of(C.LEAN, bucket(0, 0))
    assert C.rate_tests(lean, full) == (1.0, 1.0)
    assert C.median_error([10, 10, 10]) == 0.0
    assert C.brief(full) == {"profile": "full", "turns": 10, "ok": 5, "rate": 0.5, "median_s": None,
                            "unverified": 0}


def test_store_amend_withdraws_the_time(tmp_path):
    store = C.HarnessStatsStore(tmp_path / "h.json")
    store.record("m", "gpu8", "bug", "lean", True, 30)
    store.record("m", "gpu8", "bug", "lean", True, 40)
    store.amend("m", "gpu8", "bug", "lean", 40)
    store.amend("m", "gpu8", "change", "lean", 40)                # nothing counted there: ignored
    lean = C.HarnessStatsStore(tmp_path / "h.json").buckets("m", "gpu8")["bug"]["lean"]
    assert lean == {"ok": 1, "failed": 1, "times": [30.0]}


class FakeTaskStore:
    def __init__(self):
        self.parts = {}

    def state(self, run_id):
        return dict(self.parts.get(run_id) or {})

    def write(self, run_id, parts=None, **_):
        self.parts.setdefault(run_id, {}).update(parts or {})


def test_amend_run_once_and_only_passes(tmp_path):
    from types import SimpleNamespace

    services = SimpleNamespace(settings=SimpleNamespace(paths=SimpleNamespace(data_dir=str(tmp_path))))
    C.forget_stores()
    store, task_store = C.store_for(services), FakeTaskStore()
    store.record("m", "gpu8", "bug", "full", True, 12)
    task_store.write("r1", parts={C.OUTCOME_PART: {"model": "m", "machine": "gpu8", "kind": "bug", "profile": "full",
                                                   "success": True, "seconds": 12, "amended": ""}})
    task_store.write("r2", parts={C.OUTCOME_PART: {"model": "m", "machine": "gpu8", "kind": "bug", "profile": "full",
                                                   "success": False, "seconds": None, "amended": ""}})
    assert C.amend_run(services, task_store, "r1", "reverted") is True
    assert C.amend_run(services, task_store, "r1", "regenerated") is False             # once
    assert C.amend_run(services, task_store, "r2", "reverted") is False                # a failure stays a failure
    assert C.amend_run(services, task_store, "missing", "reverted") is False
    assert store.buckets("m", "gpu8")["bug"]["full"] == {"ok": 0, "failed": 1, "times": []}
    assert task_store.state("r1")[C.OUTCOME_PART]["amended"] == "reverted"
    C.forget_stores()


def test_regenerate_and_undo_amend_the_harness_outcomes(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.agents.strategy.strategy_budget import current_machine
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import FIRST, MODEL, fix_script, make_project, runner_with_small_model

    C.forget_stores()
    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        fake.scripts = fix_script()
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=FIRST, model=MODEL,
                                                       language="en", verification="light")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        first = C.store_for(services).buckets(MODEL, await current_machine(services))
        fake.scripts = fix_script()
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message="", model=MODEL,
                                                       language="en", verification="light", regenerate=True)))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, await current_machine(services)

    conversation, first, machine = asyncio.run(scenario())
    runs = runner.task_store.runs(conversation["id"])
    assert len(runs) == 2
    outcomes = [runner.task_store.state(run["id"]).get(C.OUTCOME_PART) for run in runs]
    assert all(outcome and outcome["model"] == MODEL for outcome in outcomes), outcomes
    profile, kind = outcomes[0]["profile"], outcomes[0]["kind"]
    assert first[kind][profile]["ok"] == 1 and outcomes[0]["success"] is True
    assert outcomes[0]["amended"] == "regenerated" and outcomes[1]["amended"] == ""
    counts = C.store_for(services).buckets(MODEL, machine)[kind][profile]
    assert (counts["ok"], counts["failed"]) == (1, 1)               # the regenerated turn passed, the first amended

    # Undoing the regenerated turn's changes amends it too, once
    checkpoint = runner.task_store.state(runs[1]["id"]).get("checkpoint")
    assert outcomes[1]["success"] and checkpoint, outcomes[1]
    services.checkpoints.restore(conversation["id"], checkpoint["id"])
    assert runner.task_store.state(runs[1]["id"])[C.OUTCOME_PART]["amended"] == "reverted"
    counts = C.store_for(services).buckets(MODEL, machine)[kind][profile]
    assert (counts["ok"], counts["failed"]) == (0, 2) and counts["times"] == []
    assert C.amend_run(services, runner.task_store, runs[1]["id"], "again") is False
    C.forget_stores()
