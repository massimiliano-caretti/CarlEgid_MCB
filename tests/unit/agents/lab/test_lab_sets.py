"""
The lab's sets kept apart and the A/B's pre-registration (EV-9, EV26-23: engine/agents/lab/case_sets.py,
preregistration.py, ab.py, scripts/eval/lab_ab.py):

  - every case is development / regression / unseen; a case without a set (every file before EV-9) is regression;
  - an unseen case's content never reaches the development tooling: the lab's overview, the gate's report, SG-4's
    case list (its suite run skips it), the A/B verdict's rows;
  - an A/B that improves only seen cases and loses an unseen one is "reject"; an incomplete run "inconclusive";
  - the metric, the stop rule and the criteria are written before the run and checked after: a plan or a case
    changed during the run makes it "inconclusive", whatever the cases say.
No model, no GPU.
"""

from __future__ import annotations

import asyncio
import json

from engine.agents.lab import ab, case_sets, gate, ledger
from engine.agents.lab import preregistration as prereg
from engine.agents.lab import scripted as sc
from engine.agents.lab.lab_files import LabFiles
from engine.agents.replay import suite
from engine.agents.replay.records import ReplayFiles, append_line
from tests.support.script_folders import add_script_folders
from tests.unit.agents.lab.lab_cases import TEXT_CASE, case
from tests.unit.agents.lab.test_lab_ab_idle import arm, shot

SECRET = "Held-out request about the quarterly totals"


def armed(sets: dict[str, str], **cases):
    return {case_id: {**row, "set": sets.get(case_id, "regression")} for case_id, row in arm(**cases).items()}


# --------------------------------------------------------------------------- #
# Sets
# --------------------------------------------------------------------------- #

def test_a_case_without_a_set_is_regression_and_an_unseen_row_loses_its_content():
    assert case_sets.set_of({}) == case_sets.set_of({"set": "nonsense"}) == case_sets.REGRESSION
    assert case_sets.set_of({"set": "development"}) == case_sets.DEVELOPMENT
    row = {"id": "u1", "title": SECRET, "note": "n", "conversation_id": "c", "message_id": "m", "last": {"passed": True}}
    hidden = case_sets.redacted(row, case_sets.UNSEEN)
    assert hidden["title"] == "" and hidden["note"] == "" and hidden["conversation_id"] is None
    assert hidden["hidden"] is True and hidden["set"] == "unseen" and hidden["last"] == {"passed": True}
    assert case_sets.redacted(row)["title"] == SECRET and case_sets.redacted(row)["set"] == "regression"
    assert case_sets.counts([{}, {"set": "unseen"}, {"set": "development"}]) == {
        "development": 1, "regression": 1, "unseen": 1}
    assert sc.problems(case(TEXT_CASE, set="secret")) == ["set: development | regression | unseen"]
    assert sc.problems(case(TEXT_CASE, set="unseen")) == [] and sc.problems(TEXT_CASE) == []


def test_unseen_cases_never_reach_the_lists_and_the_suite_run_skips_them(services):
    files = ReplayFiles(services.settings.paths.data_dir, None)
    for case_id, case_set, title in (("seen", None, "A seen request"), ("held", "unseen", SECRET)):
        line = {"format": 1, "id": case_id, "user_id": None, "title": title, "note": title,
                "source": {"request": title, "model": "m9", "conversation_id": "c1", "message_id": case_id},
                "baseline": {}}
        append_line(files.cases_file, {**line, **({"set": case_set} if case_set else {})})
    views = {view["id"]: view for view in map(suite.case_view, suite.cases(files))}
    assert views["seen"]["title"] == "A seen request" and views["seen"]["set"] == "regression"
    assert views["held"]["title"] == "" and views["held"]["message_id"] is None and views["held"]["hidden"]
    assert [c["id"] for c in suite.suite_cases(files)] == ["seen"]           # only the gate and the A/B run it
    scripted = [{**case(TEXT_CASE, id="u-scripted", title=SECRET, set="unseen"), "kind": sc.KIND_SCRIPTED}]
    rows = ledger.entries(scripted, files, None)
    assert SECRET not in json.dumps(rows) and {r["id"]: r["set"] for r in rows}["u-scripted"] == "unseen"
    live = gate.live_cases(files)
    assert SECRET not in json.dumps(live) and {r["case_id"] for r in live} == {"seen", "held"}
    from engine.api.routes.system import eval_lab
    from engine.security.auth.access_policy import Access

    view = eval_lab.overview(services, Access(user=None, local=True))
    assert SECRET not in json.dumps(view, default=str) and view["sets"]["unseen"] == 1


def test_the_gate_report_runs_an_unseen_case_but_keeps_only_its_id_set_and_outcome():
    lost = {"case_id": "held", "title": SECRET, "set": "unseen", "passed": False, "verified": False,
            "regression": True, "verdict": "worse", "error": SECRET, "skipped": "", "worse_dimensions": ["answer"]}
    kept = {"case_id": "seen", "title": "A seen case", "passed": True, "verified": True, "skipped": ""}
    report = gate.report([lost, kept], [], [], run_id="g1", started_at="now", seconds=1.0)
    assert report["ok"] is False and report["lost"][0]["case_id"] == "held" and report["lost"][0]["set"] == "unseen"
    assert SECRET not in json.dumps(report) and report["sets"] == {"development": 0, "regression": 1, "unseen": 1}


# --------------------------------------------------------------------------- #
# The A/B decision with the sets
# --------------------------------------------------------------------------- #

def test_an_ab_that_improves_only_seen_cases_and_loses_an_unseen_one_is_reject():
    sets = {"dev": "development", "reg": "regression", "held": "unseen"}
    off = armed(sets, dev=shot(tool_errors=1), reg=shot(tool_errors=1), held=shot())
    worse = asyncio.run(ab.compare_arms(off, armed(sets, dev=shot(), reg=shot(), held=shot(status="stuck")), None, sets))
    decided = ab.decide(worse)
    assert decided["decision"] == ab.REJECT and decided["worse_cases"] == ["held"]
    assert decided["sets"]["unseen"]["worse"] == 1 and decided["sets"]["development"]["better"] == 1
    # the unseen case ran OFF and has no result ON: lost, so reject (a seen case without a result: not decided)
    on = armed(sets, dev=shot(), reg=shot())
    on["held"] = {"status": "failed", "after": None, "errors": [SECRET], "seconds": 1, "set": "unseen"}
    lost = asyncio.run(ab.compare_arms(off, on, None, sets))
    assert ab.decide(lost)["decision"] == ab.REJECT and ab.decide(lost)["unseen_lost"] == ["held"]
    assert SECRET not in json.dumps(lost)                                     # its error never in the verdict
    no_result = {"status": "failed", "after": None, "errors": ["boom"], "seconds": 1, "set": "regression"}
    seen_missing = asyncio.run(ab.compare_arms(off, {**armed(sets, dev=shot(), held=shot()), "reg": no_result}, None,
                                               sets))
    assert ab.decide(seen_missing)["decision"] == ab.INCONCLUSIVE
    better = asyncio.run(ab.compare_arms(off, armed(sets, dev=shot(), reg=shot(), held=shot()), None, sets))
    assert ab.decide(better)["decision"] == ab.KEEP


def test_an_incomplete_run_or_a_changed_plan_is_inconclusive(tmp_path):
    sets = {"a": "regression", "held": "unseen"}
    cases = [case(TEXT_CASE, id="a"), case(TEXT_CASE, id="held", set="unseen")]
    files = LabFiles(tmp_path, None)
    plan = prereg.plan("plan1", "agent.x", False, True, cases, seed=42, live=False, case_kind="scripted")
    files.write_plan(plan)
    assert {c["id"]: c["set"] for c in plan["cases"]} == sets and SECRET not in json.dumps(plan)
    marks = {c["id"]: {"case_fingerprint": prereg.case_fingerprint(c)} for c in cases}
    off = {k: {**v, **marks[k]} for k, v in armed(sets, a=shot(tool_errors=1), held=shot()).items()}
    on = {k: {**v, **marks[k]} for k, v in armed(sets, a=shot(), held=shot()).items()}
    assert prereg.check(plan, files.read_plan("plan1"), off, on) == []
    rows = asyncio.run(ab.compare_arms(off, on, None, prereg.planned_sets(plan)))
    assert ab.decide(rows)["decision"] == ab.KEEP
    # the ON arm never ran (it failed): every planned case "not run", the run incomplete
    problems = prereg.check(plan, files.read_plan("plan1"), off, {}, incomplete=True)
    rows = asyncio.run(ab.compare_arms(off, {}, None, prereg.planned_sets(plan)))
    assert problems == [prereg.INCOMPLETE] and ab.decide(rows, problems)["decision"] == ab.INCONCLUSIVE
    # the criteria edited after the run started: inconclusive, even with a better case
    edited = {**plan, "criteria": {**plan["criteria"], "keep": "anything"}}
    (files.plans_dir / "plan1.json").write_text(json.dumps(edited), encoding="utf-8")
    problems = prereg.check(plan, files.read_plan("plan1"), off, on)
    rows = asyncio.run(ab.compare_arms(off, on, None, prereg.planned_sets(plan)))
    assert problems == [prereg.PLAN_CHANGED] and ab.decide(rows, problems)["decision"] == ab.INCONCLUSIVE
    assert prereg.check(plan, None, off, on) == [prereg.PLAN_MISSING]
    # a case edited between the plan and its arm (a new baseline is a new criterion)
    changed = {**on, "a": {**on["a"], "case_fingerprint": "another"}}
    assert prereg.check(plan, plan, off, changed) == [prereg.CASES_CHANGED]
    # a worse case with a changed plan is not decided either: the run cannot be trusted
    worse = asyncio.run(ab.compare_arms(off, {**on, "held": {**on["held"], "after": shot(status="stuck")}}, None, sets))
    assert ab.decide(worse, [prereg.PLAN_CHANGED])["decision"] == ab.INCONCLUSIVE
    assert ab.decide(worse, [prereg.INCOMPLETE])["decision"] == ab.REJECT


def test_the_plans_folder_never_shows_up_as_a_verdict(tmp_path):
    files = LabFiles(tmp_path, None)
    files.write_plan(prereg.plan("p1", "agent.x", False, True, [TEXT_CASE], seed=42, live=False, case_kind="scripted"))
    rows = asyncio.run(ab.compare_arms(armed({}, a=shot()), armed({}, a=shot())))
    files.write_verdict(ab.verdict_record("agent.x", False, True, rows, started_at="now", seed=42, live=False,
                                          verdict_id="p1", plan=files.read_plan("p1")))
    verdicts = files.verdicts()
    assert [v["id"] for v in verdicts] == ["p1"] and verdicts[0]["plan"]["id"] == "p1"
    assert verdicts[0]["problems"] == [] and verdicts[0]["decision"] == ab.NO_GAIN


# --------------------------------------------------------------------------- #
# scripts/eval/lab_ab.py: the plan written before the arms, checked after
# --------------------------------------------------------------------------- #

def test_the_script_writes_the_plan_first_and_an_arm_failure_gives_an_inconclusive_verdict(tmp_path, monkeypatch):
    add_script_folders("eval")
    import lab_ab as script

    cases = [{**case(TEXT_CASE, id="a"), "kind": sc.KIND_SCRIPTED},
             {**case(TEXT_CASE, id="held", title=SECRET, set="unseen"), "kind": sc.KIND_SCRIPTED}]
    seen_plans = []

    def run_arm(args, value, plan_id):
        plan = LabFiles(args.data_dir, args.user).read_plan(plan_id)
        seen_plans.append(plan)                                  # the plan exists before each arm
        marks = {c["id"]: {"case_fingerprint": prereg.case_fingerprint(c), "set": case_sets.set_of(c)} for c in cases}
        made = arm(a=shot(tool_errors=1 if value == "false" else 0), held=shot())
        return {k: {**v, **marks[k]} for k, v in made.items()}

    monkeypatch.setattr(script, "_cases", lambda kind, data_dir, user: cases)
    monkeypatch.setattr(script, "_run_arm", run_arm)
    argv = ["--switch", "agent.max_steps", "--data-dir", str(tmp_path), "--json"]
    assert script.main(argv) == 0
    verdict = LabFiles(tmp_path, None).verdicts()[0]
    assert verdict["decision"] == ab.KEEP and verdict["plan"]["id"] == verdict["id"] == seen_plans[0]["id"]
    assert len(seen_plans) == 2 and SECRET not in json.dumps(verdict)

    def failing(args, value, plan_id):
        if value == "true":
            raise RuntimeError("the 'true' arm failed")
        return run_arm(args, value, plan_id)

    monkeypatch.setattr(script, "_run_arm", failing)
    assert script.main(argv) == 2
    newest = max(LabFiles(tmp_path, None).verdicts(), key=lambda v: v["finished_at"])
    assert newest["decision"] == ab.INCONCLUSIVE and newest["problems"] == [prereg.INCOMPLETE]
