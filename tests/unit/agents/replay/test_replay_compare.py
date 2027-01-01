"""
The comparison of a replay (engine/agents/replay/compare.py), the permission policy's decisions, the suite's result
lines and metric (suite.judged_result / report), the files' format (records.py) and the model judge's agreement rule
(engine/api/replay_judge.py). Pure functions: no engine.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from engine.agents.replay import compare as cmp
from engine.agents.replay import permission_policy as policy
from engine.agents.replay import suite
from engine.agents.replay.records import ReplayFiles, append_line, read_lines, rewrite_lines
from engine.agents.replay.turn_source import ReplaySource
from engine.agents.runs.task_store.common import action_signature
from engine.api.replay_judge import make_judge, verdict_of


def shot(**parts):
    base = {"status": "finished", "answer": "The scene has a goldfish in a bowl.", "tools": [], "files": [],
            "timings": {"first_token_s": 2.0, "total_s": 60.0}, "tokens": {"prompt": 1000, "output": 200},
            "problems": {"denied": 0, "tool_errors": 0, "errors": 0, "problem_decisions": 0, "repairs": 0},
            "visual": [], "checks": [], "receipts": {"ok": 0, "failed": 0}}
    return {**base, **parts}


def verdicts(before, after, judged=None):
    result = cmp.compare(before, after, judged)
    return {d["dimension"]: d["verdict"] for d in result["dimensions"]}, result


def tool(name, ok=True, denied=False, **arguments):
    return {"name": name, "signature": action_signature(name, arguments), "ok": ok, "denied": denied}


def video(size=1000, exists=True):
    return {"name": "scene.mp4", "kind": "video", "size": size, "exists": exists, "path": "/x/scene.mp4"}


# --------------------------------------------------------------------------- #
# Verdicts per dimension
# --------------------------------------------------------------------------- #

def test_identical_runs_are_the_same_on_every_decidable_dimension():
    found, result = verdicts(shot(), shot())
    assert found == {"status": "same", "answer": "same", "tools": "same", "files": "same", "visual": "not_comparable",
                     "checks": "not_comparable", "problems": "same", "first_token": "same", "total_time": "same",
                     "tokens": "same"}
    assert result["verdict"] == "same" and result["cost"] == "same"
    assert not cmp.needs_judge(shot(), shot(answer="  The scene has a goldfish\nin a bowl. "))   # whitespace only


def test_the_answer_needs_the_model_only_when_code_cannot_decide():
    before, after = shot(), shot(answer="The scene has a goldfish and a castle in a bowl.")
    assert cmp.needs_judge(before, after)
    found, result = verdicts(before, after)
    answer = next(d for d in result["dimensions"] if d["dimension"] == "answer")
    assert found["answer"] == "not_comparable" and answer["by"] == "code"
    assert answer["evidence"]["added_words"] == 3 and answer["evidence"]["removed_words"] == 0
    assert 0 < answer["evidence"]["similarity"] < 1 and answer["before"] == 8 and answer["after"] == 11
    judged = {"verdict": "better", "votes": [{"vote": "B"}, {"vote": "A"}], "reason": "more complete"}
    found, result = verdicts(before, after, judged)
    answer = next(d for d in result["dimensions"] if d["dimension"] == "answer")
    assert found["answer"] == "better" and answer["by"] == "model" and answer["evidence"]["judge"] == judged
    assert result["verdict"] == "better"
    # Disagreeing votes: no verdict, the votes kept as evidence
    found, result = verdicts(before, after, {"verdict": None, "votes": [{"vote": "A"}, {"vote": "A"}]})
    assert found["answer"] == "not_comparable"
    # An empty answer is decided by code
    assert verdicts(before, shot(answer=""))[0]["answer"] == "worse"
    assert verdicts(shot(answer=""), after)[0]["answer"] == "better"


def test_tools_files_visual_checks_problems_and_cost():
    calls = [tool("render", scene="fish")]
    assert verdicts(shot(tools=calls), shot(tools=calls))[0]["tools"] == "same"
    assert verdicts(shot(tools=calls), shot(tools=[tool("render", ok=False, scene="fish")]))[0]["tools"] == "worse"
    assert verdicts(shot(tools=[tool("render", denied=True, scene="x")]), shot(tools=calls))[0]["tools"] == "better"
    assert verdicts(shot(tools=calls), shot(tools=[tool("render", scene="horse")]))[0]["tools"] == "not_comparable"

    assert verdicts(shot(files=[video()]), shot(files=[video(size=900)]))[0]["files"] == "same"
    assert verdicts(shot(files=[video()]), shot(files=[]))[0]["files"] == "worse"
    assert verdicts(shot(files=[video(size=0)]), shot(files=[video()]))[0]["files"] == "better"
    assert verdicts(shot(files=[video()]), shot(files=[video(exists=False)]))[0]["files"] == "worse"

    assert verdicts(shot(visual=[3]), shot(visual=[5]))[0]["visual"] == "better"
    assert verdicts(shot(visual=[4]), shot(visual=[4, 4]))[0]["visual"] == "same"
    assert verdicts(shot(visual=[5]), shot(visual=[2]))[0]["visual"] == "worse"

    passed, failed = [{"kind": "verification", "status": "passed"}], [{"kind": "verification", "status": "failed"}]
    assert verdicts(shot(checks=failed), shot(checks=passed))[0]["checks"] == "better"
    assert verdicts(shot(checks=passed), shot(checks=failed))[0]["checks"] == "worse"
    assert verdicts(shot(receipts={"ok": 1, "failed": 0}), shot(receipts={"ok": 0, "failed": 1}))[0]["checks"] == "worse"

    worse = shot(problems={"denied": 0, "tool_errors": 2, "errors": 0, "problem_decisions": 1, "repairs": 1})
    assert verdicts(shot(), worse)[0]["problems"] == "worse"

    slow = shot(timings={"first_token_s": 2.2, "total_s": 90.0}, tokens={"prompt": 600, "output": 100})
    found, result = verdicts(shot(), slow)
    assert (found["first_token"], found["total_time"], found["tokens"]) == ("same", "worse", "better")
    assert result["cost"] == "worse" and result["verdict"] == "same"          # cost never changes the quality verdict
    assert verdicts(shot(timings={}), shot())[0]["total_time"] == "not_comparable"
    assert verdicts(shot(status="finished"), shot(status="question"))[0]["status"] == "worse"


def test_the_overall_verdict_any_worse_wins():
    rows = [cmp.dimension("answer", "better"), cmp.dimension("files", "worse")]
    assert cmp.overall(rows, cmp.QUALITY) == "worse"
    assert cmp.overall([cmp.dimension("answer", "not_comparable")], cmp.QUALITY) == "not_comparable"


# --------------------------------------------------------------------------- #
# Permission policy
# --------------------------------------------------------------------------- #

def test_the_policy_decides_each_dialog():
    allowed = {action_signature("deploy", {"target": "staging"})}
    denied = {action_signature("deploy", {"target": "prod"})}
    staging = {"tool": "deploy", "arguments": {"target": "staging"}}
    prod = {"tool": "deploy", "arguments": {"target": "prod"}}
    other = {"tool": "deploy", "arguments": {"target": "qa"}}
    same = policy.SAME_AS_ORIGINAL
    assert policy.decide(staging, policy.ASK, False, allowed, denied).note() == {
        "tool": "deploy", "decision": "", "reason": "left_to_person", "irreversible": ""}
    assert policy.decide(staging, same, False, allowed, denied).decision == "allow_once"
    assert policy.decide(prod, same, False, allowed, denied).reason == "reapplied"
    assert policy.decide(prod, same, False, allowed, denied).decision == "deny"
    assert policy.decide(other, same, False, allowed, denied).reason == "new_denied"
    mail = {"tool": "send_email", "arguments": {"to": "a@b.c"}}
    assert policy.decide(mail, same, False, {action_signature("send_email", {"to": "a@b.c"})}, set()).reason == \
        "irreversible_refused"
    install = {"tool": "run_shell", "arguments": {"command": "pip install x"}, "package_install": {"pip": ["x"]}}
    assert policy.decide(install, policy.ASK, False, set(), set()).note()["irreversible"] == "install"
    delete = {"tool": "delete_file", "arguments": {"path": "a"}, "destructive": True}
    assert policy.decide(delete, same, False, set(), set()).decision == "deny"
    # An explicit confirmation stays the person's even when irreversible actions are allowed
    assert policy.decide(delete, same, True, set(), set()).reason == "confirmation_left"
    assert "send_email" in policy.request_rules()["ask"]


# --------------------------------------------------------------------------- #
# Suite results, the metric and the files
# --------------------------------------------------------------------------- #

def record(verdict, answer="same", seconds=600, status="done"):
    return {"id": "r1", "status": status, "seconds": seconds, "created_at": "2026-12-18T10:00:00",
            "comparison": {"verdict": verdict, "cost": "same",
                           "dimensions": [{"dimension": "answer", "verdict": answer}]}, "errors": ["boom"]}


def test_passed_verified_and_regression():
    case = {"id": "c1", "expect": "not_worse"}
    ok = suite.judged_result(case, record("same"), "s1", None)
    assert ok["passed"] and ok["verified"] and not ok["regression"] and ok["error"] == ""
    unverified = suite.judged_result(case, record("better", answer="not_comparable"), "s1", None)
    assert unverified["passed"] and not unverified["verified"]
    regression = suite.judged_result(case, record("worse"), "s2", {"passed": True})
    assert not regression["passed"] and regression["regression"]
    failed = suite.judged_result(case, record("same", status="failed"), "s2", {"passed": True})
    assert failed["verdict"] is None and failed["regression"] and failed["error"] == "boom"
    assert not suite.judged_result({"id": "c2", "expect": "better"}, record("same"), "s1", None)["passed"]


def test_verified_correct_solutions_per_hour():
    results = [{"case_id": "a", "seconds": 1200, "passed": True, "verified": True, "verdict": "same"},
               {"case_id": "b", "seconds": 1200, "passed": True, "verified": True, "verdict": "better"},
               {"case_id": "c", "seconds": 600, "passed": True, "verified": False, "verdict": "better"},
               {"case_id": "d", "seconds": 600, "passed": False, "verified": False, "verdict": "worse",
                "regression": True}]
    report = suite.report(results, {"a": "Goldfish"})
    assert report["seconds"] == 3600 and report["hours"] == 1 and report["verified_per_hour"] == 2
    assert (report["passed"], report["verified"], report["unverified"], report["failed"]) == (3, 2, 1, 1)
    assert report["regressions"] == ["d"] and report["worse"] == ["d"] and report["per_case"][0]["title"] == "Goldfish"
    assert suite.report([])["verified_per_hour"] is None


def test_the_files_are_plain_jsonl_per_user(tmp_path):
    files = ReplayFiles(tmp_path, "u1")
    assert files.cases_file == tmp_path / "replay" / "u1" / "cases.jsonl"
    source = ReplaySource(request="Draw a horse", model="m", allowed=["sig"])
    append_line(files.cases_file, {"format": 1, "id": "c1", "user_id": "u1", "source": source.to_dict()})
    with files.cases_file.open("a", encoding="utf-8") as handle:
        handle.write("not json\n")                                   # a broken line is skipped, never fatal
    append_line(files.cases_file, {"format": 1, "id": "c2", "user_id": "u2"})
    assert [c["id"] for c in read_lines(files.cases_file)] == ["c1", "c2"]
    assert [c["id"] for c in suite.cases(files)] == ["c1"]           # another user's line is never read as ours
    assert ReplaySource.from_dict({**source.to_dict(), "a_future_field": 1}) == source
    assert rewrite_lines(files.cases_file, lambda item: item["id"] != "c1") == 1
    lines = files.cases_file.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "not json" and json.loads(lines[1])["id"] == "c2"          # an unreadable line is kept
    assert files.run_path("../escape") is None and ReplayFiles(tmp_path, None).folder.name == "guest"


# --------------------------------------------------------------------------- #
# The model judge
# --------------------------------------------------------------------------- #

def test_the_judge_gives_a_verdict_only_when_both_orders_agree():
    assert verdict_of("B", "A") == "better" and verdict_of("A", "B") == "worse" and verdict_of("TIE", "TIE") == "same"
    assert verdict_of("A", "A") is None and verdict_of(None, "A") is None
    replies = iter([{"content": "WINNER: B\nREASON: complete"}, {"content": "WINNER: A\nREASON: complete"}])
    asked = []

    async def chat(model, messages, think=None, options=None):
        asked.append(model)
        return next(replies)

    judge = make_judge(SimpleNamespace(ollama=SimpleNamespace(chat=chat)))
    judged = asyncio.run(judge("m", "Draw a fish", "a fish", "a goldfish in a bowl"))
    assert asked == ["m", "m"] and judged["verdict"] == "better" and judged["reason"] == "complete"
    assert asyncio.run(judge(None, "x", "a", "b")) is None
