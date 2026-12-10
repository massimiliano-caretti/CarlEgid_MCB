"""
PC-8.15, the loop issue -> verified patch -> draft PR -> CI -> targeted fix (engine/integrations/forge/ci_compare.py,
commit_evidence.py, engine/tools/git/forge.py), offline with the FAKE `gh` of test_git_forge.py plus the check runs
of a commit and `pr ready`:

  - a failing check is "introduced" when it passes on the base, "pre_existing" when it fails there too (or when every
    failing test it names already failed in the local baseline), "unknown" otherwise; the brief names only the
    introduced ones, says there is nothing to fix when all are pre-existing, and stops at the attempts' limit;
  - the evidence ties the recorded tests to the exact commit: identical content -> exact, a later edit -> changed;
  - the PR description carries it (commit hash, environment); action=evidence posts it as a comment, action=ready
    marks the draft ready: both outward (always ask), nothing is published by the loop itself;
  - the targeted loop is off by default: forge_ci answers as before and never reads the base's checks.
"""

from __future__ import annotations

import json
import os
import sys

import pytest

from engine.integrations.forge import ci_compare, commit_evidence
from engine.integrations.forge.base import FAIL, PASS, Check
from engine.integrations.forge.github import parse_check_runs
from tests.unit.integrations.forge import test_git_forge as base_test
from tests.unit.integrations.forge.test_git_forge import (  # noqa: F401
    call, context_for, forge_settings, gh_calls, repo, run)

EXTRA = '''if args[:1] == ["api"] and "/check-runs" in args[1]:
    print(json.dumps(load("base_checks.json", {"check_runs": []})))
    sys.exit(0)
if args[:2] == ["pr", "ready"]:
    print("ready")
    sys.exit(0)
if args[:1] == ["api"]:'''


@pytest.fixture()
def fake_gh(tmp_path, monkeypatch):
    """test_git_forge's fake gh, which also answers the check runs of a commit and `pr ready`."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    state = tmp_path / "gh_state"
    state.mkdir()
    script = bin_dir / "gh"
    fake = base_test.FAKE_GH.replace('if args[:1] == ["api"]:', EXTRA, 1)
    script.write_text(fake.replace("__PYTHON__", sys.executable))
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_STATE", str(state))
    return state


def _check(name: str) -> Check:
    return Check(name=name, state=FAIL, workflow="CI")


def test_failures_are_told_apart_and_the_brief_targets_only_the_new_ones():
    failing = [_check("test"), _check("lint"), _check("docs"), _check("e2e")]
    locations = {"test": {"tests": ["tests/test_app.py::test_add"], "files": ["app.py:2"]},
                 "docs": {"tests": ["tests/test_docs.py::test_links"]}, "e2e": {"tests": ["tests/test_ui.py::t"]}}
    rows = ci_compare.classify(failing, {"test": PASS, "lint": FAIL}, locations, {"tests/test_docs.py::test_links"})
    assert [row["origin"] for row in rows] == ["introduced", "pre_existing", "pre_existing", "unknown"]
    text = "\n".join(ci_compare.brief(rows, commit="a" * 40, base="main", base_sha="b" * 40, rounds=1, limit=3))
    assert "TARGETED FIX ATTEMPT 1 of 2" in text and "run_tests target=tests/test_app.py::test_add" in text
    assert "Already failing on the base" in text and "CI / lint" in text and "aaaaaaaaaaaa" in text
    old_only = [row for row in rows if row["origin"] == "pre_existing"]
    assert "nothing to fix in this PR" in "\n".join(ci_compare.brief(old_only, commit="a", base="main", base_sha="",
                                                                     rounds=1, limit=3))
    assert "LIMIT REACHED" in "\n".join(ci_compare.brief(rows, commit="a", base="main", base_sha="", rounds=3, limit=3))
    assert ci_compare.options({}) == {"loop": False, "attempts": 2}
    assert ci_compare.round_limit({"max_ci_rounds": 3}) == 3
    assert ci_compare.round_limit({"max_ci_rounds": 5, "ci_fix_loop": True, "ci_fix_attempts": 9}) == 5
    assert ci_compare.round_limit({"max_ci_rounds": 5, "ci_fix_loop": True, "ci_fix_attempts": 1}) == 2


def test_check_runs_of_a_commit_are_parsed():
    checks = parse_check_runs({"check_runs": [
        {"name": "test", "status": "completed", "conclusion": "failure",
         "html_url": "https://github.com/a/b/actions/runs/5/job/6"},
        {"name": "lint", "status": "completed", "conclusion": "success"},
        {"name": "slow", "status": "in_progress", "conclusion": None}]})
    assert [(c.name, c.state) for c in checks] == [("test", "fail"), ("lint", "pass"), ("slow", "pending")]
    assert checks[0].run_id == "5" and checks[0].job_id == "6" and parse_check_runs(None) == []


def test_gitlab_ready_drops_the_draft_prefix(monkeypatch, tmp_path):
    import asyncio

    from engine.integrations.forge.base import PullRequest
    from engine.integrations.forge.gitlab import GitLabClient

    client = GitLabClient(tmp_path, "glab")
    sent = []

    async def pr_view(number):
        return PullRequest(number=number, title="Draft: fix the parser")

    async def api(path, *fields, method="GET", file_fields=()):
        sent.append((path, fields, method))
        return {}

    monkeypatch.setattr(client, "pr_view", pr_view)
    monkeypatch.setattr(client, "api", api)
    asyncio.run(client.pr_ready(4))
    assert sent == [("projects/:id/merge_requests/4", ("title=fix the parser",), "PUT")]


def _record_green(services, repo):
    """An earlier turn: its delivery report says the tests passed, its environment record holds the exact content."""
    from engine.coding.verification import environment_record as records

    records.save(services.settings.paths.data_dir, {
        "id": "env1", "project": str(repo.resolve()), "sandbox": {"kind": "bubblewrap"},
        "python": {"version": "3.12.3"}, "managers": [], "content": records.content_snapshot(repo)})


def _delivery(services, conversation_id):
    services.conversations.add_message(conversation_id, "assistant", "Fixed.", attachments=[{
        "id": "d1", "kind": "delivery_report", "name": "delivery_report",
        "tests": {"status": "passed", "runs": [{"source": "run_tests", "ok": True, "passed": 5, "failed": 0,
                                                "failing": [], "after_last_change": True}]}}])


def test_the_evidence_is_tied_to_the_exact_commit(services, repo):
    context = context_for(services, repo)
    _delivery(services, context.conversation_id)
    run(repo, "switch", "-q", "-c", "fix/12-empty")
    (repo / "app.py").write_text("def add(a, b):\n    return a + b\n")
    _record_green(services, repo)                                     # the tests ran on the uncommitted change
    run(repo, "commit", "-qam", "fix(app): return the sum")
    head = run(repo, "rev-parse", "HEAD")
    found = commit_evidence.evidence(context, repo, head, "origin/main")
    assert found["status"] == "exact" and found["record_id"] == "env1" and "bubblewrap" in found["environment"]
    (repo / "app.py").write_text("def add(a, b):\n    return b + a\n")
    run(repo, "commit", "-qam", "fix(app): commutative")
    later = commit_evidence.evidence(context, repo, run(repo, "rev-parse", "HEAD"), "origin/main")
    assert later["status"] == "changed" and later["files"] == ["app.py"]
    text = "\n".join(commit_evidence.markdown(found, "pending"))
    assert f"`{head[:12]}`" in text and "exactly the content of this commit" in text and "CI: pending" in text


def test_draft_pr_with_evidence_then_targeted_ci_fix_and_publishing_that_asks(services, repo, fake_gh):
    forge_settings(services, ci_fix_loop=True, ci_fix_attempts=1)
    context = context_for(services, repo)
    _delivery(services, context.conversation_id)
    run(repo, "switch", "-q", "-c", "fix/12-empty")
    (repo / "app.py").write_text("def add(a, b):\n    return a + b\n")
    _record_green(services, repo)
    run(repo, "commit", "-qam", "fix(app): return the sum")
    head = run(repo, "rev-parse", "HEAD")
    assert call(services, "git_push", {}, context).ok
    created = call(services, "forge_pr", {"action": "create", "title": "fix(app): return the sum", "issue": "12",
                                          "summary": "add() subtracted."}, context)
    assert created.ok, created.output
    pr = json.loads((fake_gh / "pr.json").read_text())
    assert pr["isDraft"] and "## Evidence" in pr["body"] and f"`{head[:12]}`" in pr["body"]
    assert "exactly the content of this commit" in pr["body"] and "Environment: bubblewrap" in pr["body"]
    assert created.cards[0]["commit"] == head[:12] and created.cards[0]["evidence"] == "exact"
    # CI fails; the same check passes on the base: brought by this change, one targeted attempt
    base_sha = run(repo, "rev-parse", "origin/main")
    (fake_gh / "base_checks.json").write_text(json.dumps({"check_runs": [
        {"name": "test", "status": "completed", "conclusion": "success"}]}))
    failed = call(services, "forge_ci", {"action": "failures"}, context)
    assert "Brought by this change:" in failed.output and "TARGETED FIX ATTEMPT 1 of 1" in failed.output
    assert f"base main @ {base_sha[:12]}" in failed.output and "tests/test_app.py::test_add" in failed.output
    assert failed.cards[0]["checks"][0]["origin"] == "introduced" and failed.cards[0]["commit"] == head[:12]
    assert any(f"commits/{base_sha}/check-runs" in " ".join(c["args"]) for c in gh_calls(fake_gh))
    # the next failing head reaches the attempts' limit: no more pushes
    (repo / "app.py").write_text("def add(a, b):\n    return b + a\n")
    run(repo, "commit", "-qam", "fix(app): commutative")
    assert call(services, "git_push", {}, context).ok
    second = call(services, "forge_ci", {"action": "failures"}, context)
    assert "LIMIT REACHED" in second.output
    run(repo, "commit", "-q", "--allow-empty", "-m", "chore: again")
    assert not call(services, "git_push", {}, context).ok
    # the evidence of the new head as a comment, then ready: outward tools, both shown in the dialog
    tool = services.tools.get("forge_pr")
    assert tool.outward and services.permissions.policy_for("forge_pr") == "ask"
    assert "READY" in tool.permission_summary({"action": "ready", "number": 7})
    assert "evidence" in tool.permission_summary({"action": "evidence", "number": 7})
    posted = call(services, "forge_pr", {"action": "evidence", "number": 7}, context)
    assert posted.ok, posted.output
    comment = next(c for c in gh_calls(fake_gh) if c["args"][:2] == ["pr", "comment"])
    assert "## Evidence" in comment["stdin"] and run(repo, "rev-parse", "HEAD")[:12] in comment["stdin"]
    assert "CI: failed on this commit" in comment["stdin"]
    assert call(services, "forge_pr", {"action": "ready", "number": 7}, context).ok
    assert any(c["args"][:3] == ["pr", "ready", "7"] for c in gh_calls(fake_gh))


def test_the_targeted_loop_is_off_by_default(services, repo, fake_gh):
    forge_settings(services, pr_evidence=False)
    context = context_for(services, repo)
    run(repo, "switch", "-q", "-c", "fix/13")
    (repo / "app.py").write_text("def add(a, b):\n    return a + b\n")
    run(repo, "commit", "-qam", "fix(app): sum")
    assert call(services, "git_push", {}, context).ok
    assert call(services, "forge_pr", {"action": "create", "title": "fix"}, context).ok
    assert "## Evidence" not in json.loads((fake_gh / "pr.json").read_text())["body"]    # pr_evidence off
    failed = call(services, "forge_ci", {"action": "failures"}, context)
    assert "TARGETED" not in failed.output and "Fix the cause locally" in failed.output
    assert not any("/check-runs" in " ".join(c["args"]) for c in gh_calls(fake_gh))
    assert "origin" not in failed.cards[0]["checks"][0]
