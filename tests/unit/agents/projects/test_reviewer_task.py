"""
PC-7 gaps, a project's reviewer task: it runs the PC-7.3 reviewer role through run_role (its brief, the earlier tasks'
diff as facts, its review_verdict checked by the contract and bound to the snapshot it reviewed), never the coding
team's TeamRoles().review; and its findings are then re-checked by code (finding_check): a high finding about a file
that is not there is refuted, one whose quoted code is at the cited line keeps the task from being done. The
sub-agent is a fake: no model.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from engine.agents.delegation.outcome import SpecialistOutcome
from engine.agents.projects import actions, integration, workers
from engine.agents.projects.coordinator import Coordinator
from engine.agents.projects.handoff import RESULT_FENCE, Evidence, RoleResult
from engine.agents.projects.review_check import recheck
from engine.agents.projects.store import ProjectStore
from engine.coding.workspace.work_snapshot import snapshot_of


def block(status="done", findings=(), verdict="approve", snapshot="") -> str:
    data = {"status": status, "summary": "reviewed", "evidence": [{"kind": "command", "text": "read a.py"}],
            "artifacts": [{"kind": "review_verdict", "verdict": verdict, "findings": list(findings)}],
            "checked_snapshot": snapshot}
    return f"```{RESULT_FENCE}\n{json.dumps(data)}\n```"


WRITE = "```" + RESULT_FENCE + "\n" + json.dumps(
    {"status": "done", "summary": "ok", "evidence": [{"kind": "command", "text": "edited"}]}) + "\n```"


@pytest.fixture()
def reviewed(services, tmp_path, monkeypatch):
    folder = tmp_path / "code"
    folder.mkdir()
    (folder / "app.py").write_text("x = 1\n")
    seen: list[dict] = []

    async def no_team_review(*args, **kwargs):
        raise AssertionError("the team's reviewer ran instead of the reviewer role")

    def outcome_with(findings, verdict):
        async def fake_outcome(agent, task, context, isolation=None, accept=False):
            root = isolation.project_root if isolation is not None else None
            seen.append({"agent": agent, "task": task, "definition": getattr(context, "custom_agent_definition", None),
                         "root": root})
            if agent != "reviewer":
                (root / "a.py").write_text("a = 1\n")
                return SpecialistOutcome(agent, WRITE, run_id="w1")
            snapshot = snapshot_of(context.project_root) or "tree:none"
            return SpecialistOutcome(agent, block(findings=findings, verdict=verdict, snapshot=snapshot),
                                     run_id="r1")
        return fake_outcome

    async def no_wait(services, model_name, run_id=""):
        return 0.0

    monkeypatch.setattr("engine.agents.specialists.team_mode.TeamRoles.review", no_team_review)
    monkeypatch.setattr("engine.agents.delegation.background.wait_for_model", no_wait)

    def go(findings=(), verdict="approve", known=lambda name: False):
        monkeypatch.setattr("engine.agents.specialists.specialist_runner.run_specialist_outcome",
                            outcome_with(findings, verdict))
        seen.clear()
        project = actions.create(services, None, {"goal": "Add a", "folder": str(folder), "plan": [
            {"id": "a", "title": "Write a", "role": "implementer", "files": ["a.py"]},
            {"id": "r", "title": "Review it", "role": "reviewer", "needs": ["a"]}]})
        store = ProjectStore(services.database)

        async def run():
            coordinator = Coordinator(store, project.id, workers.executor_for(services, project), known=known,
                                      changes=lambda p, t, c: integration.save_changes(services, p, t, c))
            return await coordinator.run()
        asyncio.run(run())
        return store.task(project.id, "r"), seen
    return go


@pytest.mark.parametrize("known", [lambda name: False, lambda name: name == "reviewer"])
def test_the_reviewer_task_runs_the_reviewer_role_with_the_diff_as_facts(reviewed, known):
    from engine.agents.roles import registry

    task, seen = reviewed(known=known)
    review = [item for item in seen if item["agent"] == "reviewer"]
    assert len(review) == 1, [item["agent"] for item in seen]
    assert review[0]["definition"] is registry.get("reviewer").definition
    message = review[0]["task"]
    assert "Changes to review (a.py" in message and "+a = 1" in message and "Snapshot now:" in message
    assert "Task r of project" in message, "the brief did not reach the role"
    assert task.status == "done" and task.result["checked_snapshot"], task.result


def test_a_refuted_finding_does_not_block_and_a_confirmed_one_does(reviewed):
    phantom = {"severity": "high", "file": "missing.py", "line": 3, "message": "`boom()` crashes"}
    task, _ = reviewed(findings=[phantom], verdict="approve")
    assert task.status == "done"
    assert any("refuted" in item["text"] and "missing.py" in item["text"] for item in task.result["evidence"])
    real = {"severity": "high", "file": "a.py", "line": 1, "message": "`a = 1` shadows the module's a"}
    task, _ = reviewed(findings=[real], verdict="approve")
    assert task.status == "blocked"
    assert any("high finding not refuted by code" in blocker for blocker in task.result["blockers"])
    assert any("confirmed" in item["text"] for item in task.result["evidence"])


def test_the_recheck_never_turns_a_blocked_review_into_done(tmp_path):
    (tmp_path / "a.py").write_text("a = 1\n")
    art = {"kind": "review_verdict", "verdict": "changes_requested",
           "findings": [{"severity": "high", "file": "gone.py", "line": 1, "message": "broken"},
                        {"severity": "low", "file": "a.py", "line": 1, "message": "style"}]}
    result = RoleResult("blocked", artifacts=[json.dumps(art)], evidence=[Evidence("command", "read")],
                        blockers=["broken"])
    checked = recheck(result, tmp_path, "")
    assert checked.status == "blocked" and checked.blockers == ["broken"]
    assert any("refuted" in item.text for item in checked.evidence)
    plain = RoleResult("done", evidence=[Evidence("command", "x")])
    assert recheck(plain, tmp_path).evidence == [Evidence("command", "x")]          # no artefact: untouched
