"""
Audit 2026-10-14 #4: a verification result that could not be obtained (checker crashed, output unparsable, tool
missing, timeout) is never accepted as clean. Three outcomes everywhere: passed / failed / could not verify.

  - the verdict schema (engine/agents/review/verdict.py): what is a valid model verdict, what is "could not verify";
  - the result verifier of complex tasks: an unreadable verdict is not ok (and the chat says "Not verified");
  - delegation acceptance: a crashing domain report_check / an unreadable judgement -> accepted None, "NOT VERIFIED";
  - coding: the light diff review and the remote reviewer record "Not verified" on the card; a crashed linter /
    type checker (non-zero exit, nothing readable) is a skipped row, not a checked tool; unreadable bandit output is
    "not run"; a crashing check of the verification session is a skipped reason.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.review.verdict import COULD_NOT_VERIFY, FAILED, PASSED, parse_model_verdict


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# The verdict schema
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text, status, problems", [
    ('{"ok": true, "problems": []}', PASSED, ()),
    ('{"ok": false, "problems": ["the PDF is missing"]}', FAILED, ("the PDF is missing",)),
    ('```json\n{"ok": "false", "problems": "the chart is missing"}\n```', FAILED, ("the chart is missing",)),
    ('{"ok": "no", "problems": {"tests": "not run"}}', FAILED, ("tests: not run",)),
    ('["a bug in f()"]', FAILED, ("a bug in f()",)),
    ('{"problems": ["x is wrong"]}', FAILED, ("x is wrong",)),
    ("no json at all", COULD_NOT_VERIFY, ()),
    ("", COULD_NOT_VERIFY, ()),
    ('{"ok": false, "problems": []}', COULD_NOT_VERIFY, ()),          # negative without a problem: not a verdict
    ('{"ok": "maybe", "problems": []}', COULD_NOT_VERIFY, ()),
    ('{"problems": []}', COULD_NOT_VERIFY, ()),
    ('{"ok": true, "problems": 3}', COULD_NOT_VERIFY, ()),
    ("[]", COULD_NOT_VERIFY, ()),
])
def test_model_verdict_schema(text, status, problems):
    verdict = parse_model_verdict(text)
    assert verdict.status == status and verdict.problems == problems
    assert verdict.passed is (status == PASSED) and verdict.verified is (status != COULD_NOT_VERIFY)
    assert bool(verdict.reason) is (status == COULD_NOT_VERIFY)


# --------------------------------------------------------------------------- #
# Result verifier of complex tasks (the audit's reproduction: unreadable -> ok=True)
# --------------------------------------------------------------------------- #

class _Client:
    def __init__(self, answer):
        self.answer = answer

    async def chat(self, model, messages, think=None, options=None):
        if isinstance(self.answer, Exception):
            raise self.answer
        return {"content": self.answer}


def _verify(answer, tool_log=(("t", True),), files=()):
    from engine.agents.specialists.result_verifier import ResultVerifier

    return run(ResultVerifier(_Client(answer), "m").verify("request", "answer", list(tool_log), list(files)))


def test_result_verifier_three_outcomes():
    unreadable = _verify("I think it is fine")
    assert not unreadable.ok and not unreadable.verified and unreadable.status == COULD_NOT_VERIFY
    assert unreadable.problems == [] and unreadable.reason
    crashed = _verify(RuntimeError("backend down"))
    assert crashed.status == COULD_NOT_VERIFY and "RuntimeError" in crashed.reason
    assert _verify('{"ok": true, "problems": []}').ok
    failed = _verify('{"ok": false, "problems": ["the chart is missing"]}')
    assert failed.status == FAILED and failed.problems == ["the chart is missing"]
    objective = _verify("garbage", tool_log=[("make_chart", False)])      # objective problems hold without a verdict
    assert objective.status == FAILED and "make_chart" in objective.problems[0]


def test_chat_result_check_says_not_verified_and_runs_no_fix_round(monkeypatch):
    from engine.agents.chat.verification import TurnVerificationMixin
    from engine.agents.specialists import result_verifier

    async def verify(self, *args, **kwargs):
        return result_verifier.VerificationReport(COULD_NOT_VERIFY, [], "the answer has no JSON verdict")

    monkeypatch.setattr(result_verifier.ResultVerifier, "verify", verify)
    events = []

    async def emit(event):
        events.append(event)

    class Loop:
        closed_by_system, tool_log, produced_files = False, [], []
        side_query = None

        def add_note(self, note):
            raise AssertionError("no fix round without problems")

    runner = TurnVerificationMixin()
    runner._services = SimpleNamespace(ollama=None)
    assert run(runner._verify_and_fix(Loop(), "q", "final", "m", emit)) == "final"
    assert any("Not verified" in json.dumps(event, default=str) for event in events)


# --------------------------------------------------------------------------- #
# Delegation acceptance and the domain report_check
# --------------------------------------------------------------------------- #

def test_report_check_crash_is_could_not_verify_not_clean():
    from engine.agents.specialists.specialist_runner import _report_check

    def broken(report, outputs):
        raise KeyError("citation table")

    domain = SimpleNamespace(agent=SimpleNamespace(name="legal", report_check=broken))
    transcript = SimpleNamespace(tool_outputs=lambda: [])
    verdict = _report_check(domain, transcript)("the report")
    assert verdict.status == COULD_NOT_VERIFY and "KeyError" in verdict.reason
    good = SimpleNamespace(agent=SimpleNamespace(name="legal", report_check=lambda report, outputs: []))
    assert _report_check(good, transcript)("r").passed
    bad = SimpleNamespace(agent=SimpleNamespace(name="legal", report_check=lambda report, outputs: ["art. 9 unknown"]))
    assert _report_check(bad, transcript)("r").problems == ("art. 9 unknown",)


def test_acceptance_judgement_and_outcome_not_verified():
    from engine.agents.delegation.acceptance import accepted_value, judged_verdict, verdict_parts
    from engine.agents.delegation.outcome import SpecialistOutcome

    class Loop:
        def __init__(self, answer):
            self.answer = answer

        async def side_query(self, request, max_answer_tokens=600):
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

    assert run(judged_verdict(Loop(RuntimeError("down")))).status == COULD_NOT_VERIFY
    assert run(judged_verdict(Loop("looks fine to me"))).status == COULD_NOT_VERIFY
    problems, unverified = verdict_parts(run(judged_verdict(Loop("no json"))), "acceptance judgement")
    assert problems == [] and unverified[0].startswith("acceptance judgement: ")
    assert accepted_value([], unverified) is None and accepted_value([], []) is True
    assert accepted_value(["x"], unverified) is False
    outcome = SpecialistOutcome("legal", report="r", accepted=None, unverified=["report check: KeyError: 'x'"])
    header = outcome.header()
    assert "DONE BUT NOT VERIFIED" in header and "Not verified: report check" in header
    assert "Do NOT present this result as checked" in header and outcome.not_verified
    assert outcome.to_dict()["unverified"] == ["report check: KeyError: 'x'"]
    clean = SpecialistOutcome("legal", report="r", accepted=True)
    assert "COMPLETE" in clean.header() and not clean.not_verified


# --------------------------------------------------------------------------- #
# Coding: diff review, remote reviewer, static checks, security gate, session crashes
# --------------------------------------------------------------------------- #

def test_light_diff_review_unreadable_is_a_not_verified_row(monkeypatch):
    from engine.agents.review.evidence_port import collect_evidence
    from engine.coding.strategies import code_verifier

    monkeypatch.setattr(code_verifier, "turn_diff", lambda context: "--- a\n+++ b\n+x = 1\n")

    async def status(text):
        return None

    async def ask(prompt):
        return "The changes look reasonable."

    loop = SimpleNamespace(tool_log=[], tool_outputs=[])
    context = SimpleNamespace(status=status)
    assert run(code_verifier._review_diff(context, "req", "ans", "m", ask=ask, loop=loop)) == []
    skipped = [row["text"] for row in collect_evidence(loop).skipped]
    assert any("Not verified (diff review)" in text for text in skipped), skipped

    async def failing(prompt):
        return '{"ok": false, "problems": ["f() never returns"]}'
    assert run(code_verifier._review_diff(context, "req", "ans", "m", ask=failing, loop=loop)) == ["f() never returns"]


def test_remote_reviewer_without_verdict_is_recorded(monkeypatch):
    from engine.agents.strategy.expert_call import ExpertSession
    from engine.coding.strategies import code_verifier

    monkeypatch.setattr(code_verifier, "turn_diff", lambda context: "+x = 1\n")
    session = ExpertSession.__new__(ExpertSession)
    session.roles = {"reviewer": "remote-model"}
    session.request_text = "req"

    async def ask(*args, **kwargs):
        return ""                                         # no budget / not approved / failed call
    session.ask = ask
    session.budget, session.calls = 3, []
    loop = SimpleNamespace(modified_files=[], task_recorder=None, _trace=None)
    assert run(session.review(loop, SimpleNamespace(), "final")) == []
    assert any("review by remote-model" in row["text"] for row in loop.verification_gaps)


def _checker(tmp_path, code, output):
    from engine.coding.verification.static_checks import LIGHT, StaticChecker, _FileTool, parse_ruff

    root = tmp_path / "p"
    root.mkdir(parents=True)
    (root / "a.py").write_text("x = 1\n")

    async def executor(command, cwd, timeout, env):
        return code, output

    checker = StaticChecker(root, level=LIGHT, executor=executor, work_dir=tmp_path / "w")
    checker.file_tools = lambda relative: [_FileTool("ruff", lambda rel, f: ["ruff", str(f)], parse_ruff)]
    return run(checker.check(["a.py"], {"a.py": None}, allowance=lambda: 60.0, project_scope=False))


def test_crashed_linter_is_not_verified_never_clean(tmp_path):
    crashed = _checker(tmp_path / "1", 2, "error: Failed to parse ruff.toml: unknown field `lin`")
    assert "ruff" not in crashed.checked
    assert any(s.startswith("ruff not verified on a.py: exit code 2") and "ruff.toml" in s for s in crashed.skipped)
    clean = _checker(tmp_path / "2", 0, "[]")
    assert "ruff" in clean.checked and not clean.skipped and not clean.new
    found = _checker(tmp_path / "3", 1, json.dumps([{"code": "F821", "message": "undefined name 'y'",
                                                     "location": {"row": 1}}]))
    assert [p.code for p in found.new] == ["F821"] and "ruff" in found.checked
    timed_out = _checker(tmp_path / "4", -1, "Timed out after 30 s")
    assert "ruff" not in timed_out.checked and any("did not finish" in s for s in timed_out.skipped)


def test_project_type_checker_crash_is_not_verified(tmp_path):
    from engine.coding.verification.static_checks import StaticChecker, StaticOutcome, _ProjectTool, parse_mypy

    async def executor(command, cwd, timeout, env):
        return 2, "mypy: error: Cannot find implementation or library stub for module named 'pkg'"

    checker = StaticChecker(tmp_path, executor=executor, work_dir=tmp_path / "w")
    outcome = StaticOutcome()
    run(checker._run_project_tool(_ProjectTool("mypy", ["mypy", "."], parse_mypy), ["a.py"], {"a.py": None}, outcome,
                                  lambda: 60.0, lambda seconds: None))
    assert "mypy" not in outcome.checked and outcome.skipped[0].startswith("mypy not verified: exit code 2")


def test_unreadable_bandit_output_is_not_run(tmp_path):
    from engine.coding.verification.security_gate import SecurityGate

    root = tmp_path / "p"
    root.mkdir()
    (root / "a.py").write_text("import subprocess\nsubprocess.call(c, shell=True)\n")
    gate = SecurityGate(root, level="standard", work_dir=tmp_path / "w")
    gate.tool = lambda name: f"/usr/bin/{name}" if name == "bandit" else None

    async def executor(command, cwd, timeout, env):
        return 2, "Traceback (most recent call last):\n  ...\nImportError: cannot import name 'x'"

    gate.executor = executor
    outcome = run(gate.check({"a.py": None}))
    assert "bandit" not in outcome.checked
    assert {"what": "sast: bandit", "why": "unreadable output (exit code 2)"} in outcome.not_run


def test_crashing_session_check_is_a_skipped_reason():
    from engine.coding.verification.session_checks import _not_verified

    report = SimpleNamespace(skipped=[])
    _not_verified(report, "security checks", RuntimeError("bandit segfault"))
    _not_verified(report, "security checks", RuntimeError("bandit segfault"))
    assert report.skipped == ["security checks not verified: the check crashed (RuntimeError: bandit segfault)"]


def test_card_with_a_verification_gap_is_never_ok():
    from engine.agents.review.card import build_card
    from engine.agents.review.evidence_port import collect_evidence, record_unverified

    loop = SimpleNamespace(tool_log=[], tool_outputs=[])
    record_unverified(loop, "diff review", "the answer has no JSON verdict")
    record_unverified(loop, "diff review", "the answer has no JSON verdict")            # recorded once
    evidence = collect_evidence(loop)
    evidence.executions_after_edit = ["run_python"]                 # the code was exercised: still not "ok"
    card = build_card(level="light", evidence=evidence)
    assert card["status"] == "partial"
    assert [row["text"] for row in card["skipped"]] == [
        "Not verified (diff review): the answer has no JSON verdict"]


def test_static_parsers_still_exported_from_static_checks():
    from engine.coding.verification import static_checks, static_parsers

    for name in ("Problem", "ERROR", "WARNING", "parse_ruff", "parse_mypy", "parse_eslint", "_relative_to"):
        assert getattr(static_checks, name) is getattr(static_parsers, name)
    assert static_checks.__name__ == "engine.coding.verification.static_checks"     # a module or its package
