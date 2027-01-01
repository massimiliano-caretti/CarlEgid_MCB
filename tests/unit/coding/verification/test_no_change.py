"""
A change asked, no file changed (engine/coding/verification/no_change.py): bench / PC-7 2026-12-12, "Done. Added
half(x) to calc.py" and "Changed invoicing/totals.py: ..." came back with an empty diff and nothing caught them.

  - the final gate (small models) no longer skips a turn that changed no file: one note, then "still open";
  - the claim check contradicts "done" / "fixed" / "I changed X" when the request asked for a change and the
    project did not change; unknown (a command ran without its snapshot) never contradicts anything;
  - a question, an explanation or a plan never asks for a change;
  - a project's writing role that says done with an empty diff in its worktree is blocked, never done.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from engine.agents.review.claims import CONTRADICTED, SUPPORTED, check_claims, claims_state, extract_claims
from engine.agents.review.evidence_port import TestRun, TurnEvidence
from engine.coding.verification import final_gate, no_change
from tests.unit.coding.verification.test_final_gate import make_loop


def unchanged_loop(root: Path, request: str, **options):
    loop = make_loop(root, request, **options)
    loop.modified_files = []
    loop.intent = None
    return loop


def test_change_requested_reads_the_request(tmp_path):
    assert no_change.change_requested(unchanged_loop(tmp_path, "apply_discount(200, 10) returns 190, fix it"))
    assert no_change.change_requested(unchanged_loop(tmp_path, "Add a function half(x) to calc.py"))
    assert not no_change.change_requested(unchanged_loop(tmp_path, "Explain how apply_discount works"))
    assert not no_change.change_requested(unchanged_loop(tmp_path, "Why does the test fail?"))
    plan = unchanged_loop(tmp_path, "Fix the bug in parser.py")
    plan._ctx.plan_mode = True
    assert not no_change.change_requested(plan)
    read_only = unchanged_loop(tmp_path, "Fix the bug in parser.py")
    read_only.intent = SimpleNamespace(action="modify", read_only=True)
    assert not no_change.change_requested(read_only)
    asked = unchanged_loop(tmp_path, "whatever")
    asked.intent = SimpleNamespace(action="modify", read_only=False)
    assert no_change.change_requested(asked)


def test_project_changed_by_edit_tools_or_unknown_after_commands(tmp_path):
    loop = unchanged_loop(tmp_path, "Fix it")
    assert no_change.project_changed(loop) is False
    (tmp_path / "a.py").write_text("x = 1\n")
    loop._services.checkpoints = SimpleNamespace(turn_changes=lambda _c: [(tmp_path / "a.py", "x = 0\n")])
    assert no_change.project_changed(loop) is True
    put_back = unchanged_loop(tmp_path, "Fix it", changes=[(tmp_path / "a.py", "x = 1\n")])     # edited and restored
    assert no_change.project_changed(put_back) is False
    commands = unchanged_loop(tmp_path, "Fix it")
    commands._commands_snapshot_tried = True                 # a command ran, no snapshot to compare: unknown
    assert no_change.project_changed(commands) is None and no_change.finding(commands) == ""


def test_commands_changed_against_the_turn_snapshot(tmp_path, monkeypatch):
    from engine.coding.workspace import command_snapshot

    loop = unchanged_loop(tmp_path, "Fix it")
    loop._commands_snapshot_tried = True
    store = loop._services.checkpoints
    store.turn_token = lambda _c: "t9"
    store.snapshots = lambda _c: [{"ref": "refs/carlegid/c1/3-t9", "token": "t9"}, {"ref": "refs/carlegid/c1/2-t8"}]
    rows = [("A", "__pycache__/a.cpython-312.pyc"), ("A", ".pytest_cache/v/x")]
    monkeypatch.setattr(command_snapshot, "differences", lambda snapshot: list(rows))
    assert no_change.project_changed(loop) is False           # caches only: nothing of the project changed
    rows.append(("M", "calc.py"))
    assert no_change.project_changed(loop) is True


def test_final_gate_notes_once_then_reports(tmp_path):
    loop = unchanged_loop(tmp_path, "Add a function half(x) to calc.py")
    assert asyncio.run(final_gate.end_gate(loop))
    assert no_change.FINDING in loop.notes[0] and "Nothing is reverted" in loop.notes[0]
    assert not asyncio.run(final_gate.end_gate(loop))         # once: the end goes on, reported as still open
    assert len(loop.notes) == 1
    assert final_gate.report_lines(loop) == [f"Still open at the end of the turn: {no_change.FINDING}"]


def test_final_gate_silent_without_a_change_request_or_on_a_large_model(tmp_path):
    question = unchanged_loop(tmp_path, "Explain how calc.py works")
    assert not asyncio.run(final_gate.end_gate(question)) and final_gate.report_lines(question) == []
    large = unchanged_loop(tmp_path, "Add a function half(x) to calc.py", model="qwen3-coder:30b")
    assert not asyncio.run(final_gate.end_gate(large)) and large.notes == []
    no_rounds = unchanged_loop(tmp_path, "Add a function half(x) to calc.py", rounds=0)   # rounds 0: reported only
    assert not asyncio.run(final_gate.end_gate(no_rounds)) and no_rounds.notes == []
    assert final_gate.report_lines(no_rounds) == [f"Still open at the end of the turn: {no_change.FINDING}"]


def evidence(requested: bool, changed, edits: int = 0) -> TurnEvidence:
    facts = TurnEvidence(edits=edits, test_runs=[TestRun(ok=True, passed=3, after_last_edit=True, full_suite=True)],
                         full_suite_status="passed")
    facts.change_requested, facts.project_changed = requested, changed
    return facts


ANSWER = "Done. Added `half(x)` to calc.py. The task is complete. All existing tests passed (3/3)."


def test_claims_of_a_change_with_nothing_changed_are_contradicted():
    report = check_claims(ANSWER, evidence(True, False))
    kinds = {claim.kind: claim.status for claim in report.claims}
    assert kinds == {"complete": CONTRADICTED, "changed": CONTRADICTED, "tests_pass": SUPPORTED}
    assert "No file was changed" in report.correction_block("en")
    state = claims_state(report)
    assert state["claimed_done"] and not state["verified"]
    fixed = check_claims("I fixed the rounding in totals.py.", evidence(True, False))
    assert fixed.claims[0].status == CONTRADICTED
    # A bare "Done." is not a claim (the final gate's no-change check covers it), as before
    assert extract_claims("Done.") == []


def test_claims_stand_when_the_project_changed_or_it_cannot_be_told():
    for changed in (True, None):
        report = check_claims(ANSWER, evidence(True, changed, edits=1))
        assert all(claim.status == SUPPORTED for claim in report.claims), changed
    # No change asked (a question answered): "done" is not contradicted, a claimed file change still is
    report = check_claims(ANSWER, evidence(False, False))
    kinds = {claim.kind: claim.status for claim in report.claims}
    assert kinds["complete"] == SUPPORTED and kinds["changed"] == CONTRADICTED


def test_change_claims_never_crowd_out_the_test_claims():
    text = " ".join(f"Added helper_{n} to util.py." for n in range(12)) + " All tests pass."
    report = check_claims(text, evidence(True, True, edits=1))
    kinds = [claim.kind for claim in report.claims]
    assert kinds.count("changed") == 3 and "tests_pass" in kinds


def test_a_writing_role_done_with_an_empty_diff_is_blocked(tmp_path):
    from engine.agents.projects import plan
    from engine.agents.projects.coordinator import Coordinator
    from engine.agents.projects.model import BLOCKED, DONE, Project
    from engine.agents.projects.roles import EMPTY_DIFF_NOTE, Execution
    from engine.agents.projects.store import ProjectStore
    from engine.storage.database import Database
    from tests.unit.agents.projects.test_coordinator import block

    database = Database(tmp_path / "main.sqlite3")
    try:
        store = ProjectStore(database)
        project = store.create(Project(id="", title="P", goal="Add half(x) and pow2(x) to calc.py"), plan.parse_plan([
            {"id": "a", "title": "pow2", "role": "implementer"}, {"id": "b", "title": "half", "role": "implementer"},
            {"id": "t", "title": "Test", "role": "tester", "needs": ["a"]}]))
        answers = {"a": Execution(text=block(), isolated=True, changes=["calc.py"]),
                   "b": Execution(text=block(summary="Done. Added half(x)"), isolated=True),
                   "t": Execution(text=block(), isolated=True)}           # a tester may change nothing

        async def roles(_brief, run):
            return answers[run.task.id]

        async def go():
            return await Coordinator(store, project.id, roles, changes=lambda *_: ["calc.py"], auto_replan=False).run()
        asyncio.run(go())
        tasks = {task.id: task for task in store.tasks(project.id)}
        assert (tasks["a"].status, tasks["b"].status, tasks["t"].status) == (DONE, BLOCKED, DONE)
        assert tasks["b"].note == EMPTY_DIFF_NOTE
    finally:
        database.close()
