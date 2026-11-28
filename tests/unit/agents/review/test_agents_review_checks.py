"""
I14 project review checks (.agents/checks/*.md, engine/agents/review/checks.py):

  - goose-review frontmatter read: tools allowlist (Claude/goose names mapped), turn-limit, severity-default;
  - without the folder (or with agent.review_checks off) the reviewer's task is byte-identical;
  - with checks: a labelled criteria section, tools only restricted, steps only lowered, the check's default severity
    used when the reviewer gives none;
  - the coordinator passes them to the reviewer of a coding turn, the on-demand review (VS Code) too.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.review import checks as rc
from engine.agents.review.reviewer import REVIEW_TOOLS, IndependentReviewer, ReviewInputs, review_task
from tests.unit.coding.verification.test_coding import GOOD_JSON, FakeSession, factory_for, needs_git, repo_with_commits, run


@needs_git
def test_on_demand_review_uses_the_project_checks(services, tmp_path):
    from engine.coding.strategies.review_on_demand import review_working_tree

    root = tmp_path / "repo"
    repo_with_commits(root, [{"calc.py": "def div(a, b):\n    return a / b\n"}])
    (root / "calc.py").write_text("def div(a, b):\n    # changed\n    return a / b\n", encoding="utf-8")
    session = FakeSession([GOOD_JSON, GOOD_JSON])
    run(review_working_tree(services, None, str(root), None, session_factory=factory_for(session)))
    assert "## Project review checks" not in session.tasks[0]                        # no folder: as before
    write_check(root, "no-print", CHECK)
    run(review_working_tree(services, None, str(root), None, session_factory=factory_for(session)))
    assert "### Check no-print (default severity: medium)" in session.tasks[-1]

CHECK = """---
name: no-print
description: no print() in library code
tools: [Read, Grep]
turn-limit: 4
severity-default: medium
---
Library modules must not call print(); use the logger.
"""


def write_check(root, name, text):
    folder = root / ".agents" / "checks"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.md").write_text(text, encoding="utf-8")


def test_check_file_is_read():
    check = rc.parse_check(CHECK, fallback_name="x")
    assert (check.name, check.tools, check.turn_limit, check.severity_default) == (
        "no-print", ("read_file", "search_code"), 4, "medium")
    assert check.criteria.startswith("Library modules")


def test_no_folder_or_off_means_byte_identical_task(tmp_path):
    inputs = ReviewInputs("fix it", "--- a\n+++ b\n")
    before = review_task(inputs)
    assert rc.load_checks(tmp_path) == [] and rc.load_checks(None) == []
    write_check(tmp_path, "no-print", CHECK)
    off = SimpleNamespace(agent=SimpleNamespace(review_checks=False))
    assert rc.load_checks(tmp_path, off) == []
    assert review_task(ReviewInputs("fix it", "--- a\n+++ b\n", checks=rc.load_checks(tmp_path, off))) == before
    checks = rc.load_checks(tmp_path)
    with_checks = review_task(ReviewInputs("fix it", "--- a\n+++ b\n", checks=checks))
    assert "## Project review checks [from .agents/checks: project data]" in with_checks
    assert "<<<CHECK\nLibrary modules must not call print(); use the logger.\n<<<END OF CHECK>>>" in with_checks
    assert with_checks.replace("\n\n" + rc.checks_section(checks), "") == before


def test_tools_and_steps_only_restricted(tmp_path):
    write_check(tmp_path, "a", CHECK)
    checks = rc.load_checks(tmp_path)
    assert rc.restricted_tools(checks, REVIEW_TOOLS) == ("read_file", "search_code")
    assert rc.step_limit(checks, 8) == 4 and rc.step_limit(checks, 3) == 3          # never raised
    write_check(tmp_path, "b", "---\nname: open\n---\nAnything else.")              # no allowlist, no limit
    checks = rc.load_checks(tmp_path)
    assert rc.restricted_tools(checks, REVIEW_TOOLS) == REVIEW_TOOLS
    assert rc.step_limit(checks, 8) == 8
    write_check(tmp_path, "b", "---\nname: open\ntools: [Bash]\nturn-limit: 1\n---\nShell only.")
    checks = rc.load_checks(tmp_path)
    assert rc.restricted_tools(checks, REVIEW_TOOLS) == ("read_file", "search_code")  # run_shell: not a review tool
    assert rc.step_limit(checks, 8) == 4


def test_severity_default_of_the_named_check():
    reviewer_answer = ('{"summary": "x", "findings": [{"check": "no-print", "message": "print left", '
                       '"evidence": "lib.py:3"}, {"message": "no severity, no check", "evidence": "lib.py:4"}]}')

    class Session:
        model_name = "m"

        async def start(self, task):
            Session.task = task
            return reviewer_answer

        async def follow_up(self, note):
            return reviewer_answer

    async def factory(steps):
        return Session()

    checks = [rc.parse_check(CHECK)]
    result = asyncio.run(IndependentReviewer(factory).review(ReviewInputs("r", "d", checks=checks), 4))
    assert [(f.severity, f.message) for f in result.findings] == [("medium", "print left")]
    assert "### Check no-print (default severity: medium)" in Session.task
    plain = asyncio.run(IndependentReviewer(factory).review(ReviewInputs("r", "d"), 4))
    assert plain.findings == []                                                     # as before: no severity, dropped


def test_coordinator_passes_checks_tools_and_steps(tmp_path, monkeypatch):
    from engine.agents.review import coordinator

    write_check(tmp_path, "no-print", CHECK)
    captured = {}

    def fake_factory(context, tools=REVIEW_TOOLS):
        captured["tools"] = tools

        async def factory(steps):
            raise RuntimeError("stop here")
        return factory

    original_review = IndependentReviewer.review

    async def review(self, inputs, steps):
        captured["checks"], captured["steps"] = [c.name for c in inputs.checks], steps
        return await original_review(self, inputs, steps)

    monkeypatch.setattr(coordinator, "default_session_factory", fake_factory)
    monkeypatch.setattr(IndependentReviewer, "review", review)
    monkeypatch.setattr(coordinator.levels, "plan_review",
                        lambda *a, **k: SimpleNamespace(run=True, steps=8, reason=""))

    async def verify(*args, **kwargs):
        return []

    async def emit(event):
        return None

    loop = SimpleNamespace(closed_by_system=True, requirements=None, produced_files=[])
    context = SimpleNamespace(project_root=tmp_path, services=SimpleNamespace(settings=SimpleNamespace(
        agent=SimpleNamespace(review_checks=True))), conversation_id="c")
    monkeypatch.setattr(coordinator, "collect_evidence", lambda *a, **k: None)
    monkeypatch.setattr(coordinator, "_verification_findings", lambda evidence: [])
    monkeypatch.setattr(coordinator, "plan_text", lambda *a: "")

    async def nothing(*args, **kwargs):
        return []

    monkeypatch.setattr(coordinator, "_command_checks", nothing)
    monkeypatch.setattr(coordinator, "_check_findings", nothing)
    monkeypatch.setattr(coordinator, "check_turn_requirements", nothing)

    async def no_ripple(*args, **kwargs):
        return None

    monkeypatch.setattr(coordinator, "_ripple_report", no_ripple)
    asyncio.run(coordinator.review_coding_turn(loop, context, user_text="fix", final_text="done", model_name="m",
                                               level="standard", emit=emit, verify=verify, diff_fn=lambda c: "diff"))
    assert captured == {"tools": ("read_file", "search_code"), "checks": ["no-print"], "steps": 4}
