"""
PC-8.6, the Bug Reproducer in the ordinary bug path (engine/coding/verification/bug_reproduction.py): before the fix
the role's test counts only when CarlEgid's own run fails for the reported reason (confirmed: the main agent is told
and the debugging protocol moves on; a pass or another error is not a reproduction; "not reproduced" comes back with
the missing conditions); at delivery the same test runs on the old sources and on the new ones (fixed, not fixed, not
reproduced, wrong failure, blocked by data / platform / timing / a service, not run) into proof["reproduction"].
Real pytest processes on a tiny project; the role is a fake (no model); off by default.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from engine.agents.modes.debug_mode.protocol import DebugProtocol
from engine.coding.analysis import reproduction
from engine.coding.verification import VerificationSession, bug_reproduction, delivery_evidence

BUGGY = "def clamp(x, lo, hi):\n    return x\n"
FIXED = "def clamp(x, lo, hi):\n    return max(lo, min(x, hi))\n"
REPRO = "from calc import clamp\n\n\ndef test_clamps_high():\n    assert clamp(5, 0, 3) == 3\n"
SYMPTOM = "clamp(5, 0, 3) returns 5 instead of 3"


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)


def _session(tmp_path: Path, root: Path) -> VerificationSession:
    return VerificationSession(root, python=sys.executable, store_dir=tmp_path / "store", work_dir=tmp_path / "work",
                               level="standard")


def _edit(session: VerificationSession, root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        asyncio.run(session.before_edit([root / relative]))
        _write(root, {relative: text})
        session.note_edit(root / relative)


class Recorder:
    def __init__(self):
        self.parts, self.decisions = {}, []

    def set_part(self, name, value):
        self.parts[name] = value

    def decision(self, kind, text="", **data):
        self.decisions.append((kind, text))


def _loop(root: Path, session, *, on: bool = True, test=None):
    protocol = DebugProtocol(symptom=SYMPTOM, active=True)
    protocol.repro = test
    notes: list[str] = []

    async def status(_text):
        return None

    settings = SimpleNamespace(agent=SimpleNamespace(bug_reproducer_first=on))
    services = SimpleNamespace(settings=settings)
    context = SimpleNamespace(project_root=str(root), services=services, conversation_id="c1", status=status)
    loop = SimpleNamespace(_services=services, _ctx=context, debug=SimpleNamespace(active=True, protocol=protocol),
                           verification=session, add_note=notes.append, task_recorder=Recorder(), localization=None)
    return loop, context, notes


def _project(tmp_path: Path, extra: dict[str, str] | None = None) -> Path:
    root = tmp_path / "proj"
    _write(root, {"pytest.ini": "[pytest]\n", "calc.py": BUGGY, "tests/__init__.py": "", **(extra or {})})
    return root


def _confirmed(root: Path, path: str = "tests/test_repro.py", content: str = REPRO) -> reproduction.ReproductionTest:
    return reproduction.ReproductionTest(status=reproduction.CONFIRMED, path=path,
                                         absolute=str((root / path).resolve()), content=content, symptom=SYMPTOM)


def _replay(tmp_path: Path, source: str, test_text: str = REPRO, extra: dict[str, str] | None = None) -> dict:
    root = _project(tmp_path, extra)
    session = _session(tmp_path, root)
    try:
        _edit(session, root, {"tests/test_repro.py": test_text, "calc.py": source})
        loop, context, _ = _loop(root, session, test=_confirmed(root, content=test_text))
        return asyncio.run(bug_reproduction.replay(session, context, loop))
    finally:
        session.cleanup()


def test_the_same_test_fails_before_the_fix_and_passes_after_it(tmp_path):
    data = _replay(tmp_path, FIXED)
    assert data["verdict"] == "fixed" and data["test"] == "tests/test_repro.py"
    assert data["before"]["ran"] and not data["before"]["ok"] and "assert" in data["before"]["failure"]
    assert data["before"]["reason"] and data["after"]["ok"]


def test_a_fix_that_does_not_fix_is_said(tmp_path):
    data = _replay(tmp_path, BUGGY + "\n\nVERSION = 2\n")
    assert data["verdict"] == "not_fixed" and data["after"]["ran"] and not data["after"]["ok"]


def test_a_test_that_passes_on_the_old_code_is_not_a_reproduction(tmp_path):
    data = _replay(tmp_path, FIXED, "from calc import clamp\n\n\ndef test_inside():\n    assert clamp(1, 0, 3) == 1\n")
    assert data["verdict"] == "not_reproduced" and data["before"]["ok"] and not data["after"]


def test_a_failure_on_missing_data_is_a_blocker_never_a_reproduction(tmp_path):
    reads = ("from calc import clamp\n\n\ndef test_clamps_dataset():\n"
             "    rows = open('data/prices.csv').read()\n    assert clamp(5, 0, 3) == 3\n")
    data = _replay(tmp_path, FIXED, reads)
    assert data["verdict"] == "blocked" and not data["after"]
    assert data["blockers"][0]["kind"] == "data" and "prices.csv" in data["blockers"][0]["text"]
    assert "No such file" in data["observed"] or "FileNotFoundError" in data["observed"]


def test_a_scratch_test_runs_in_the_copies_and_is_never_written_into_the_project(tmp_path):
    root = _project(tmp_path)
    session = _session(tmp_path, root)
    try:
        _edit(session, root, {"calc.py": FIXED})
        outside = str(tmp_path / "scratch" / "test_r.py")
        test = reproduction.ReproductionTest(status=reproduction.CONFIRMED, path=outside, absolute=outside,
                                             scratch=True, content=REPRO, symptom=SYMPTOM)
        loop, context, _ = _loop(root, session, test=test)
        data = asyncio.run(bug_reproduction.replay(session, context, loop))
    finally:
        session.cleanup()
    assert data["verdict"] == "fixed" and data["test"] == "test_r.py"
    assert not (root / "test_r.py").exists()


def test_without_a_test_the_delivery_says_why(tmp_path):
    root = _project(tmp_path)
    loop, context, _ = _loop(root, None, test=reproduction.ReproductionTest(symptom=SYMPTOM))
    data = asyncio.run(bug_reproduction.replay(None, context, loop))
    assert data["verdict"] == "not_run" and "no reproduction test" in data["not_run"]
    loop.bug_reproducer = {"missing_conditions": ["the production database dump"], "observed": "no error locally"}
    data = asyncio.run(bug_reproduction.replay(None, context, loop))
    assert data["verdict"] == "blocked"
    assert data["blockers"] == [{"kind": "other", "text": "the production database dump"}]


def test_blockers_are_read_from_the_output():
    kinds = {item["kind"] for item in bug_reproduction.blockers_in(
        "E   ConnectionRefusedError: [Errno 111] Connection refused\nE   TimeoutError: timed out\n"
        "this test requires Windows")}
    assert kinds == {"service", "timing", "platform"}
    assert bug_reproduction.blockers_in("AssertionError: 5 != 3") == []


# --------------------------------------------------------------------------- #
# Before the fix: the role, checked by a run
# --------------------------------------------------------------------------- #

def _answer(art: dict, status: str = "done") -> str:
    result = {"status": status, "summary": "s", "artifacts": [art],
              "evidence": [{"kind": "command", "text": "pytest tests/test_repro.py"}], "blockers": []}
    return "Done.\n```handoff-result\n" + json.dumps(result) + "\n```"


def _role(root: Path, text: str | None, art: dict, calls: list):
    async def run(name, task, context):
        calls.append((name, task, getattr(context.custom_agent_definition, "name", "")))
        if text is not None:
            _write(root, {"tests/test_repro.py": text})
        return _answer(art)
    return run


ART = {"kind": "reproduction", "reproduced": True, "command": "pytest tests/test_repro.py",
       "first_result": "assert 5 == 3", "regression_test": "tests/test_repro.py::test_clamps_high",
       "test_failed_before_fix": True, "missing_conditions": []}


def test_the_roles_test_is_confirmed_by_codes_own_run_before_the_fix(tmp_path):
    root = _project(tmp_path)
    session = _session(tmp_path, root)
    pending = reproduction.ReproductionTest(symptom=SYMPTOM, suggested="tests/test_repro_calc.py")
    loop, _, notes = _loop(root, session, test=pending)
    calls: list = []
    try:
        found = asyncio.run(bug_reproduction.before_fix(loop, "fix: " + SYMPTOM, None,
                                                        run=_role(root, REPRO, ART, calls)))
    finally:
        session.cleanup()
    assert calls and calls[0][0] == "bug-reproducer" and "Do not change the source code" in calls[0][1]
    assert found["confirmed"] and found["test"] == "tests/test_repro.py"
    assert pending.status == reproduction.CONFIRMED and pending.path == "tests/test_repro.py" and pending.content
    assert "tests/test_repro.py" in session.changed                           # a change of the turn (red/green)
    assert loop.debug.protocol.failure and any(n.startswith("[Bug reproducer]") for n in notes)
    assert loop.task_recorder.parts["reproduction"]["status"] == reproduction.CONFIRMED


def test_a_claimed_reproduction_that_passes_is_not_taken(tmp_path):
    root = _project(tmp_path, {"calc.py": FIXED})
    session = _session(tmp_path, root)
    pending = reproduction.ReproductionTest(symptom=SYMPTOM)
    loop, _, notes = _loop(root, session, test=pending)
    try:
        found = asyncio.run(bug_reproduction.before_fix(loop, SYMPTOM, None, run=_role(root, REPRO, ART, [])))
    finally:
        session.cleanup()
    assert not found["confirmed"] and found["why_not"] == "it passed on the current code"
    assert pending.status == reproduction.PENDING and "did not fail for the reported reason" in notes[-1]


def test_not_reproduced_comes_back_with_the_missing_conditions(tmp_path):
    root = _project(tmp_path)
    pending = reproduction.ReproductionTest(symptom=SYMPTOM)
    loop, context, notes = _loop(root, None, test=pending)
    art = {"kind": "reproduction", "reproduced": False, "first_result": "clamp(5, 0, 3) gave 3 here",
           "missing_conditions": ["the customer's locale settings"]}
    found = asyncio.run(bug_reproduction.before_fix(loop, SYMPTOM, None, run=_role(root, None, art, [])))
    assert found["missing_conditions"] == ["the customer's locale settings"] and not found["confirmed"]
    assert "Missing conditions: the customer's locale settings" in notes[-1] and "never claim" in notes[-1]
    proof: dict = {}
    asyncio.run(delivery_evidence.attach({"proof": proof}, None, context, loop))
    assert proof["reproduction"]["verdict"] == "blocked"
    assert proof["reproduction"]["observed"] == "clamp(5, 0, 3) gave 3 here"
    assert loop.task_recorder.parts["proof"] is proof


def test_off_by_default_nothing_runs_and_nothing_is_added(tmp_path):
    root = _project(tmp_path)
    loop, context, notes = _loop(root, None, on=False, test=reproduction.ReproductionTest(symptom=SYMPTOM))
    calls: list = []
    assert asyncio.run(bug_reproduction.before_fix(loop, SYMPTOM, None, run=_role(root, REPRO, ART, calls))) is None
    proof: dict = {}
    asyncio.run(delivery_evidence.attach({"proof": proof}, None, context, loop))
    assert not calls and not notes and "reproduction" not in proof
    from engine.core.settings.agent_coding import CodingReviewSettings
    assert CodingReviewSettings().bug_reproducer_first is False
