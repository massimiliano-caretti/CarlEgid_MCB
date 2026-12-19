"""
RSN-M1, the exposure counters (engine/agents/reasoning/counters.py, switch reasoning.exposure_counters) and the
targeted diagnostic (scripts/eval/reasoning_exposure.py): the four failure kinds told apart, the hint placed in the
slot AND kept by the note's budget ("actually sent"), activation on a deep-effort turn and bypass at normal effort
through the real ChatRunner (the hint read in the very messages the model received), and the diagnostic's two arms
on the batching fixture with a fake model (no GPU).
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.intent import IntentContract
from engine.agents.reasoning import counters, slot
from engine.agents.reasoning import turn as reasoning_turn
from engine.agents.reasoning.exposure import BAD_CHOICE, HINT_IGNORED, NO_METHOD, NO_STRUCTURE
from tests.unit.agents.reasoning.test_batching_fixture import DISTINCT_BULK, SERVICE

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "scripts" / "eval"))
import reasoning_exposure as diagnostic  # noqa: E402

BATCH = {**SERVICE, "properties": DISTINCT_BULK}
MISLEADING = {**SERVICE, "properties": DISTINCT_BULK + ["order_dependent"]}


def turn_exposure(structure: dict | None, method_hints: bool = True, raw: str | None = None) -> dict:
    """The exposure of a hard turn through the real entry point (the structure line as the model gave it)."""
    settings = SimpleNamespace(reasoning=SimpleNamespace(problem_structure=True, method_hints=method_hints))
    loop = SimpleNamespace(intent=IntentContract(goal="speed up the service"), _trace=None,
                           _services=SimpleNamespace(settings=settings))
    value = raw if structure is None else json.dumps(structure)
    return reasoning_turn.after_contract(loop, {"structure": value}).to_dict()


# --------------------------------------------------------------------------- #
# One turn: the four failure kinds, the hint's delivery
# --------------------------------------------------------------------------- #

def test_the_four_failure_kinds_are_told_apart():
    hinted = turn_exposure(BATCH)
    assert hinted["hint_sent"] and hinted["hint_delivered"] is True and hinted["chosen"] == "bin_packing@1"
    taken = ["edit_file {\"path\": \"service.py\", \"text\": \"from carlegid_math import methods; methods.bin_packing\"}"]
    ignored = ["edit_file {\"path\": \"service.py\", \"text\": \"for key in keys: fetch(key)\"}"]
    assert counters.settle(hinted, False, taken)["failure_kind"] == BAD_CHOICE
    assert counters.settle(hinted, False, ignored)["failure_kind"] == HINT_IGNORED
    assert counters.settle(hinted, True, ignored)["failure_kind"] == ""                  # verified: no failure
    assert counters.settle(hinted, None, taken)["decision_changed"] is True
    assert counters.settle(turn_exposure(MISLEADING), False, [])["failure_kind"] == NO_METHOD
    assert counters.settle(turn_exposure(None, raw='{"objective": "win"}'), False, [])["failure_kind"] == NO_STRUCTURE
    assert counters.settle(turn_exposure(None, raw=None), False, [])["failure_kind"] == NO_STRUCTURE


def test_a_hint_cut_by_the_note_budget_is_not_sent():
    contract = IntentContract(goal="speed up the service")
    loop = SimpleNamespace(intent=contract, _trace=None, _intent_budget=lambda: 60, _services=SimpleNamespace(
        settings=SimpleNamespace(reasoning=SimpleNamespace(problem_structure=True, method_hints=True))))
    exposure = reasoning_turn.after_contract(loop, {"structure": json.dumps(BATCH)})
    assert exposure.hint_sent and exposure.hint_delivered is False and contract.hint not in contract.section(60)
    assert "cut by the note's budget" in exposure.line()
    assert counters.uptake(exposure.to_dict(), ["bin_packing"]) is None          # never reached: nothing to take up
    assert slot.delivered(IntentContract(), 400) is None


def test_counts_add_up_activation_and_bypass():
    hinted = counters.settle(turn_exposure(BATCH), False, ["edit_file bin_packing"])
    rows = [counters.row(True, True, True, hinted, False, ["edit_file bin_packing"]),
            counters.row(True, False, True, None, None, []), counters.row(True, True, False, None, None, []),
            counters.row(True, True, True, None, None, []), counters.row(False, True, True, None, None, [])]
    counts = counters.tally(rows)
    assert counts["coding_turns"] == 4 and counts["active"] == 1 and counts["bypass_not_hard"] == 1
    assert counts["bypass_switch_off"] == 1 and counts["bypass_not_asked"] == 1
    assert counts["hint_placed"] == counts["hint_delivered"] == counts[BAD_CHOICE] == 1
    assert counts["with_admissible"] == 1 and counts["structure_valid"] == 1
    assert set(counters.tally([])) == set(counters.COUNTS)


# --------------------------------------------------------------------------- #
# The real ChatRunner: the hint in the prompt on a deep turn, bypass at normal effort
# --------------------------------------------------------------------------- #

def test_activation_and_bypass_through_the_real_chat_runner(services, tmp_path):
    from tests.unit.agents.intent.test_intent_contract import contract_runner
    from tests.unit.agents.strategy.test_requirements_attempts import MODEL, drain
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.agents.modes import requirements as R

    request = ("In service/records.py the records service is slow: it requests thousands of records one by one. "
               "Rewrite fetch_all(keys) so it uses the bulk endpoint, which accepts at most 200 keys per call, keep the "
               "results in the order of the keys as before, add tests for an empty list and for more than one batch, and "
               "please do not change the public API of service/api.py at all.")
    answer = ("1. Rewrite fetch_all(keys) in service/records.py to use the bulk endpoint\n2. At most 200 keys per call"
              "\n3. Keep the input order\n4. Add tests\nGOAL: fewer record requests\nSTRUCTURE: " + json.dumps(BATCH))
    services.settings.paths.data_dir = tmp_path
    services.settings.reasoning.problem_structure = services.settings.reasoning.method_hints = True
    services.settings.reasoning.exposure_counters = True

    def turn(effort: str) -> list[str]:
        runner, fake = contract_runner(services)
        plain = services.ollama.chat

        async def chat(model, messages, tools=None, think=None, options=None, **kwargs):
            if messages and str(messages[-1]["content"]).startswith("[Requirements]"):
                fake.side_questions.append(str(messages[-1]["content"]))
                return {"content": answer}
            return await plain(model, messages, tools=tools, think=think, options=options, **kwargs)
        services.ollama.chat = chat
        events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=None, message=request, model=MODEL, language="en", effort=effort, verification="light"))))
        assert events[-1]["type"] == "done"
        return [str(m["content"]) for call in fake.calls for m in call
                if m["role"] == "user" and str(m["content"]).startswith(R.NOTE_TITLE)]

    deep = turn("deep")
    assert deep and any(slot.PREFIX in note and "Solver: run_python carlegid_math.methods.bin_packing" in note
                        for note in deep)                                      # the hint in the real prompt
    normal = turn("normal")
    assert not any(slot.PREFIX in note for note in normal)
    counts = json.loads((tmp_path / counters.COUNTERS_FILE).read_text(encoding="utf-8"))
    assert counts["active"] == 1 and counts["hint_placed"] == counts["hint_delivered"] == 1
    assert counts["bypass_not_hard"] == 1 and counts["coding_turns"] == 2 and counts["outcome_unknown"] == 1


def test_off_the_turn_writes_nothing(services, tmp_path):
    services.settings.paths.data_dir = tmp_path
    turn = SimpleNamespace(services=services, loop=SimpleNamespace(), coding_task=True)
    assert counters.after_turn(None, turn) is None and not (tmp_path / "reasoning").exists()


# --------------------------------------------------------------------------- #
# The diagnostic: both arms at the hard profile, a fake model
# --------------------------------------------------------------------------- #

CASES = [{"id": "task-dev-batch", "set": "development", "source": {"request": "x", "options": {"effort": "normal"}}},
         {"id": "task-dev-misleading", "set": "development", "source": {"request": "y", "options": {"effort": "normal"}}}]


def fake_arm(name: str, overrides: dict, cases: list[dict], seeds: int) -> dict:
    """A fake model: the batching case's structure on every run; the hinted run writes the hinted batching on seed
    0 and fails, ignores it on seed 1 and fails, and passes on seed 2 (silent fails it); the misleading case has no
    admissible method."""
    assert all(c["source"]["options"]["effort"] == diagnostic.HARD_EFFORT for c in cases)
    hints = overrides["reasoning.method_hints"]
    out = {}
    for case in cases:
        runs = []
        for seed in range(seeds):
            structure = BATCH if case["id"] == "task-dev-batch" else MISLEADING
            exposure = turn_exposure(structure, method_hints=hints)
            taken = hints and seed == 0
            actions = ["edit_file {\"path\": \"records.py\", \"text\": \"" + ("methods.bin_packing(sizes, 200)" if taken
                                                                              else "for key in keys: get(key)") + "\"}"]
            verified = hints and seed == 2 and structure is BATCH
            runs.append({"seed": seed, "exposure": exposure, "verified": verified, "actions": actions})
        out[case["id"]] = runs
    return out


def test_the_diagnostic_runs_both_arms_at_the_hard_profile_and_tells_the_kinds_apart():
    report = diagnostic.diagnose(CASES, 3, fake_arm)
    batch = report["cases"][0]
    assert not batch["natural_hard"] and batch["hard"]                    # bypass at normal effort, active when hard
    kinds = [p["failure_kind"] for p in batch["pairs"]]
    assert kinds == [BAD_CHOICE, HINT_IGNORED, ""] and [p["decision_changed"] for p in batch["pairs"]] == [True, False, False]
    assert all(p["failure_kind"] == NO_METHOD for p in report["cases"][1]["pairs"])
    assert report["rescues"] == 1 and report["losses"] == 0 and report["pairs"] == 6
    assert report["hinted"]["hint_delivered"] == 3 and report["silent"]["hint_placed"] == 0
    assert report["hinted"][NO_METHOD] == 3 and report["silent"][NO_METHOD] == 0       # no matcher, no verdict
    assert report["hinted"]["decision_changed"] == 1
    assert "rescues 1, losses 0" in diagnostic.text(report)
    with pytest.raises(ValueError):
        diagnostic.diagnose([{**CASES[0], "set": "unseen"}], 3, fake_arm)


def test_the_dry_run_plans_without_running(capsys):
    assert diagnostic.main(["--dry-run", "--json"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["runs"] == len(plan["cases"]) * 3 * 2 and set(plan["arms"]) == {"silent", "hinted"}
    assert all(not gate["natural"] and gate["hard"] for gate in plan["activation"].values())
