"""
Harness profile chosen from measurements (agent.harness: auto, engine/agents/strategy/harness_choice.py):

  - the rule: pass rate first (a one-sided Fisher exact test), then the median time to a verified change; lean only
    when better beyond the noise; the kind
    of task first, all coding turns next, full before enough samples (the model card threshold);
  - the store: passed / failed / times per model, machine, kind and profile, persisted;
  - MULTI-TURN through the real ChatRunner: auto with measurements in favour of lean runs a lean turn that keeps its
    verification level and shows the evidence on the run; the turns are counted; a full turn after it in the same
    chat is unchanged; auto without measurements sends exactly the requests of harness full.
"""

from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace

from engine.agents.strategy import harness_choice as C
from engine.agents.strategy import harness_profile as H
from engine.agents.strategy import strategy_overrides as S

NEEDED = 8


def bucket(ok, failed, times=()):
    return {"ok": ok, "failed": failed, "times": list(times)}


# --------------------------------------------------------------------------- #
# The rule
# --------------------------------------------------------------------------- #

def test_not_enough_samples_keeps_full():
    choice = C.decide({"bug": {"full": bucket(9, 1), "lean": bucket(7, 0)}}, "bug", NEEDED)
    assert choice.profile == C.FULL and "not enough samples" in choice.text
    assert choice.reasons == ["full: 9/10 passed (90%)", "lean: 7/7 passed (100%)"]
    assert C.decide({}, "bug", NEEDED).profile == C.FULL


def test_pass_rate_first_then_time():
    higher = C.decide({"bug": {"full": bucket(2, 8, [100]), "lean": bucket(8, 2, [300])}}, "bug", NEEDED)
    assert higher.profile == C.LEAN and "higher pass rate" in higher.text and "bug tasks" in higher.text
    assert "median 300 s to a verified change" in higher.reasons[1]
    lower = C.decide({"bug": {"full": bucket(8, 2, [300]), "lean": bucket(2, 8, [100])}}, "bug", NEEDED)
    assert lower.profile == C.FULL
    faster = C.decide({"bug": {"full": bucket(8, 2, [300, 320]), "lean": bucket(8, 2, [100, 140])}}, "bug", NEEDED)
    assert faster.profile == C.LEAN and "faster" in faster.text
    untimed = C.decide({"bug": {"full": bucket(8, 2), "lean": bucket(8, 2, [100])}}, "bug", NEEDED)
    assert untimed.profile == C.FULL and "same score" in untimed.text           # a tie keeps full


def test_kind_first_then_all_coding_turns():
    buckets = {"bug": {"full": bucket(4, 6, [300]), "lean": bucket(2, 0, [100])},
               "change": {"full": bucket(1, 0), "lean": bucket(8, 0, [90])}}
    store = C.HarnessStatsStore(None)
    for kind, per_profile in buckets.items():
        for profile, counts in per_profile.items():
            for _ in range(counts["ok"]):
                store.record("m", "gpu8", kind, profile, True, (counts["times"] or [None])[0])
            for _ in range(counts["failed"]):
                store.record("m", "gpu8", kind, profile, False)
    measured = store.buckets("m", "gpu8")
    assert measured[C.ALL]["full"]["ok"] == 5 and measured[C.ALL]["lean"]["ok"] == 10
    choice = C.decide(measured, "bug", NEEDED)                    # bug: lean has 2 turns -> all coding turns
    assert choice.profile == C.LEAN and "all coding tasks" in choice.text and choice.evidence["scope"] == C.ALL


def test_store_persists_and_keeps_the_last_times(tmp_path):
    path = tmp_path / "harness_outcomes.json"
    store = C.HarnessStatsStore(path)
    for second in range(C.MAX_TIMES + 5):
        store.record("m", "gpu8", "bug", "lean", True, second)
    store.record("m", "gpu8", "bug", "lean", False)
    store.record("m", "gpu8", "bug", "weird", True)               # an unknown profile is not counted
    again = C.HarnessStatsStore(path).buckets("m", "gpu8")
    lean = again["bug"]["lean"]
    assert lean["ok"] == C.MAX_TIMES + 5 and lean["failed"] == 1 and len(lean["times"]) == C.MAX_TIMES
    assert lean["times"][0] == 5.0 and "weird" not in again["bug"]


def test_setting_words():
    assert H.choice_of("AUTO") == H.AUTO and H.choice_of(True) == H.FULL and H.choice_of(None) == H.FULL
    assert H.setting_of(SimpleNamespace(harness="lean")) == H.LEAN
    # the old resolution treats auto as full (behaves as full before any choice)
    assert H.resolve(SimpleNamespace(agent=SimpleNamespace(harness="auto")), None, coding=True) == H.FULL


def test_begin_turn_with_auto_never_caps_the_verification(tmp_path):
    settings = SimpleNamespace(agent=SimpleNamespace(harness="auto", strategy_overrides={}),
                               paths=SimpleNamespace(data_dir=str(tmp_path)))
    services = SimpleNamespace(settings=settings, memory_planner=None)
    recorder = SimpleNamespace(events=[], parts={})
    recorder.decision = lambda kind, text="", **data: recorder.events.append({"type": kind, "text": text, **data})
    recorder.set_part = lambda name, value: recorder.parts.__setitem__(name, value)
    model = SimpleNamespace(name="m", prompt_family="")

    async def scenario():
        from engine.agents.strategy.strategy_budget import current_machine

        C.forget_stores()
        machine = await current_machine(services)
        store = C.store_for(services)
        for _ in range(NEEDED):
            store.record("m", machine, "bug", "full", False)
            store.record("m", machine, "bug", "lean", True, 50)
        lean = await S.begin_turn(services, model, True, "Fix the bug in a.py", None, recorder)
        chat = await S.begin_turn(services, model, False, "hello", None, recorder)
        asked = await S.begin_turn(services, model, True, "Fix the bug in a.py", "lean", recorder)
        return lean, chat, asked

    lean, chat, asked = asyncio.run(scenario())
    assert (lean.profile, lean.cap_verification) == (H.LEAN, False)
    assert (chat.profile, asked.profile, asked.cap_verification) == (H.FULL, H.LEAN, True)
    auto = recorder.events[0]
    assert auto["type"] == "harness" and auto["auto"] is True and auto["harness"] == "lean"
    assert auto["reasons"] == ["full: 0/8 passed (0%)", "lean: 8/8 passed (100%), median 50 s to a verified change"]
    assert recorder.parts[C.PART]["profile"] == H.LEAN
    C.forget_stores()


# --------------------------------------------------------------------------- #
# Multi-turn through the real ChatRunner
# --------------------------------------------------------------------------- #

def test_auto_turn_is_lean_with_evidence_then_a_full_turn(services, tmp_path):
    services.settings.agent.coding_single_plan = False      # the full method, word for word
    from engine.agents.prompts import prompts as P
    from engine.agents.strategy.strategy_budget import current_machine
    from tests.unit.agents.strategy.test_strategy_overrides import run_turns
    from tests.unit.agents.chat.test_workflow_examples import FIRST, MODEL, SECOND

    C.forget_stores()
    machine = asyncio.run(current_machine(services))
    store = C.store_for(services)
    for _ in range(NEEDED):
        store.record(MODEL, machine, "bug", "full", False)
        store.record(MODEL, machine, "bug", "lean", True, 40)
    services.settings.agent.harness = "auto"
    auto_turn, = run_turns(services, tmp_path, "auto", [FIRST])
    services.settings.agent.harness = "full"
    full_turn, = run_turns(services, tmp_path, "full", [SECOND])

    # The small model's chat has the block edit format: the EDIT step names its tools (no multi_edit)
    from engine.coding.assist.edit_format import BLOCK, FORMAT_TOOLS
    lean_mode, coding_mode = (re.sub(r"\d", "0", P.with_edit_tools(text, FORMAT_TOOLS[BLOCK]))
                              for text in (P.LEAN_CODING_MODE, P.CODING_MODE))
    first = "\n".join(auto_turn["sent"][0]["messages"])            # digits are masked in the recorded messages
    assert lean_mode in first and coding_mode not in first
    harness = [d for d in auto_turn["decisions"] if d.get("type") == "harness"]
    assert len(harness) == 1 and harness[0]["text"].startswith("harness auto: lean")
    assert harness[0]["reasons"][1].startswith("lean: 8/8 passed")
    def level(turn):
        return [d for d in turn["decisions"] if d.get("type") == "verification_level"][0]["level"]
    assert level(auto_turn) == level(full_turn) != "light"         # tests and fix rounds are not cut by auto
    full_first = "\n".join(full_turn["sent"][0]["messages"])
    assert coding_mode in full_first and lean_mode not in full_first
    assert not [d for d in full_turn["decisions"] if d.get("type") == "harness"]
    counted = C.store_for(services).buckets(MODEL, machine)["bug"]
    def turns(bucket):                     # these scripted turns end without a passing run after the edit: unverified
        return bucket["ok"] + bucket["failed"] + bucket.get("unverified", 0)
    assert turns(counted["lean"]) == NEEDED + 1                    # the auto turn was counted as lean
    assert turns(counted["full"]) == NEEDED + 1                    # the full bug turn too
    C.forget_stores()


def test_auto_without_measurements_sends_the_requests_of_full(services, tmp_path):
    from tests.unit.agents.strategy.test_strategy_overrides import run_turns
    from tests.unit.agents.chat.test_workflow_examples import FIRST, SECOND

    C.forget_stores()
    full = run_turns(services, tmp_path, "full", [FIRST, SECOND])
    services.settings.agent.harness = "auto"
    C.forget_stores()
    auto = run_turns(services, tmp_path, "auto", [FIRST, SECOND])
    for before, after in zip(full, auto):
        assert before["sent"] == after["sent"]
        decision = [d for d in after["decisions"] if d.get("type") == "harness"]
        assert len(decision) == 1 and "not enough samples" in decision[0]["text"]
    C.forget_stores()


def test_an_escalated_turn_is_credited_to_the_chosen_model():
    # Review 2026-10-29: loop._config.model is the bigger model after an escalation
    from engine.coding.assist.escalation import EscalationState

    escalation = EscalationState.for_model(SimpleNamespace(name="small:7b"))
    loop = SimpleNamespace(_config=SimpleNamespace(model=SimpleNamespace(name="big:32b")),
                           assist=SimpleNamespace(escalation=escalation))
    assert C.chosen_model(loop) == "big:32b"            # not escalated: the loop's model
    escalation.mark_escalated("big:32b")
    assert C.chosen_model(loop) == "small:7b"
    assert C.chosen_model(SimpleNamespace(_config=loop._config, assist=None)) == "big:32b"


def test_an_architect_editor_turn_is_not_credited_to_the_editor():
    # review 2026-10-29: after architect -> editor loop._config.model is the editor; the profile was chosen for the
    # turn's model (the escalation state keeps it); without that state the turn is not counted
    from engine.agents.strategy.architect_editor import ArchitectPlan
    from engine.coding.assist.escalation import EscalationState

    editor, architect = SimpleNamespace(name="coder:7b"), SimpleNamespace(name="reasoner:14b")
    plan = ArchitectPlan(architect, editor, "architect_editor: on")
    config = SimpleNamespace(model=editor)
    escalation = EscalationState.for_model(SimpleNamespace(name="turn:14b"))
    loop = SimpleNamespace(_config=config, assist=SimpleNamespace(escalation=escalation), architect_plan=plan)
    assert C.chosen_model(loop) == "turn:14b"
    assert C.chosen_model(SimpleNamespace(_config=config, assist=None, architect_plan=plan)) == ""
    not_handed = SimpleNamespace(_config=SimpleNamespace(model=architect), assist=None, architect_plan=plan)
    assert C.chosen_model(not_handed) == "reasoner:14b"            # the architect wrote nothing: its own turn
