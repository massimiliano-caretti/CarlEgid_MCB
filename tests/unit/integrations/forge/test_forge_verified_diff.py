"""
F115: commit, push and PR reflect the verified diff and follow the permissions of external operations.

Offline: a temporary repository with a bare remote on disk, the fake `gh` of test_git_forge, a stub verification
session (engine/coding/verification/evidence.py records) instead of real test runs. No network, model or GPU.
"""

from __future__ import annotations

import asyncio
import os
import time
from types import SimpleNamespace

from tests.unit.integrations.forge.test_git_forge import (  # noqa: F401  (fixtures)
    OPENAI, call, context_for, fake_gh, forge_settings, repo, run)

FIXED = "def add(a, b):\n    return a + b\n"


def _verified(services, context, ok: bool = True, generation: int = 0):
    """A test run of the current turn recorded now (as run_tests would), after `generation` edits."""
    from engine.coding.verification.evidence import EvidenceLog, RunRecord
    from engine.coding.verification.loop_hooks import register

    log = EvidenceLog()
    log.generation = generation
    log.record(RunRecord(kind="test", source="run_tests", command="pytest", framework="pytest", passed=["t::a"],
                         failed=[] if ok else ["t::b"], exit_code=0 if ok else 1, duration_s=0.2))
    register(services, context.conversation_id, SimpleNamespace(evidence=log, cleanup=lambda: None))
    return log


def _age(path, seconds: float) -> None:
    stamp = time.time() + seconds
    os.utime(path, (stamp, stamp))


def _committed(repo) -> list[str]:
    return run(repo, "show", "--name-only", "--format=", "HEAD").splitlines()


def test_commit_holds_exactly_the_planned_files_and_never_the_stray_ones(services, repo):
    context = context_for(services, repo)
    run(repo, "switch", "-q", "-c", "fix/1-sum")
    (repo / "app.py").write_text(FIXED)
    (repo / "README.md").write_text("# Proj\n\nUnrelated edit of the user.\n")
    (repo / "debug.log").write_text("noise\n")
    (repo / "__pycache__").mkdir()
    (repo / "__pycache__" / "app.cpython-312.pyc").write_bytes(b"\0junk")
    (repo / "notes.py").write_text("x = 1\n")                     # a real new file stays proposed
    plan = call(services, "git_commit_plan", {"type": "fix", "subject": "return the sum"}, context)
    proposed = plan.output.rsplit("\n", 1)[-1]
    assert "debug.log" not in proposed and ".pyc" not in proposed and "notes.py" in proposed
    assert "Left out (stray untracked files" in plan.output and "debug.log" in plan.output
    done = call(services, "git_commit_changes", {"commits": [{"message": "fix(app): return the sum",
                                                              "files": ["app.py"]}]}, context)
    assert done.ok, done.output
    assert _committed(repo) == ["app.py"]
    status = [line.strip() for line in run(repo, "status", "--porcelain").splitlines()]
    assert "M README.md" in status and "?? debug.log" in status         # left as they were, never swept in
    # something staged by someone else between the plan and the commit is refused, nothing committed
    run(repo, "add", "README.md")
    head = run(repo, "rev-parse", "HEAD")
    sneaked = call(services, "git_commit_changes", {"commits": [{"message": "feat: notes", "files": ["notes.py"]}]},
                   context)
    assert not sneaked.ok and "already staged but not in the plan" in sneaked.output
    assert run(repo, "rev-parse", "HEAD") == head
    # git add -A of the plain commit tool leaves the stray files out too
    legacy = call(services, "git_commit", {"message": "chore: rest", "add_all": True}, context)
    assert legacy.ok and "Left out (stray files)" in legacy.output
    assert sorted(_committed(repo)) == ["README.md", "notes.py"]
    assert "debug.log" in run(repo, "status", "--porcelain", "--untracked-files=all")


def test_verified_commits_off_by_default_changes_nothing(services, repo):
    context = context_for(services, repo)
    (repo / "app.py").write_text(FIXED)
    done = call(services, "git_commit_changes", {"commits": [{"message": "fix: sum", "files": ["app.py"]}]}, context)
    assert done.ok and "NOT VERIFIED" not in done.output


def test_require_mode_refuses_a_file_changed_after_the_passing_tests(services, repo):
    forge_settings(services, verified_commits="require")
    context = context_for(services, repo)
    (repo / "app.py").write_text(FIXED)
    (repo / "README.md").write_text("# Proj\nmore\n")
    _age(repo / "app.py", -30)
    _age(repo / "README.md", -30)
    _verified(services, context)
    (repo / "README.md").write_text("# Proj\nedited after the tests\n")        # mtime now: after the run
    _age(repo / "README.md", 5)
    refused = call(services, "git_commit_changes", {"commits": [{"message": "fix: sum",
                                                                 "files": ["app.py", "README.md"]}]}, context)
    assert not refused.ok and "COMMIT REFUSED" in refused.output and "README.md" in refused.output
    assert "app.py" not in refused.output.split("run (current turn):", 1)[-1]
    assert run(repo, "log", "--format=%s", "-1") == "chore: initial commit"
    assert run(repo, "diff", "--cached", "--name-only") == ""                  # nothing staged either
    done = call(services, "git_commit_changes", {"commits": [{"message": "fix: sum", "files": ["app.py"]}]}, context)
    assert done.ok and _committed(repo) == ["app.py"] and "NOT VERIFIED" not in done.output
    # the plain commit tool follows the same rule
    run(repo, "add", "README.md")
    legacy = call(services, "git_commit", {"message": "docs: readme"}, context)
    assert not legacy.ok and "COMMIT REFUSED" in legacy.output


def test_require_mode_refuses_without_failed_or_stale_evidence(services, repo):
    forge_settings(services, verified_commits="require")
    context = context_for(services, repo)
    (repo / "app.py").write_text(FIXED)
    _age(repo / "app.py", -30)
    commit = {"commits": [{"message": "fix: sum", "files": ["app.py"]}]}
    nothing = call(services, "git_commit_changes", commit, context)
    assert not nothing.ok and "no recorded test run" in nothing.output
    _verified(services, context, ok=False)
    failed = call(services, "git_commit_changes", commit, context)
    assert not failed.ok and "last test run failed" in failed.output
    log = _verified(services, context)
    log.generation = 1                                                          # CarlEgid edited after the run
    stale = call(services, "git_commit_changes", commit, context)
    assert not stale.ok and "changed after the last test run" in stale.output
    assert run(repo, "log", "--format=%s", "-1") == "chore: initial commit"


def test_warn_mode_commits_and_says_what_is_not_verified(services, repo):
    forge_settings(services, verified_commits="warn")
    context = context_for(services, repo)
    _verified(services, context)
    (repo / "app.py").write_text(FIXED)
    _age(repo / "app.py", 5)
    done = call(services, "git_commit_changes", {"commits": [{"message": "fix: sum", "files": ["app.py"]}]}, context)
    assert done.ok and "NOT VERIFIED" in done.output and "app.py" in done.output


def test_a_later_turn_uses_the_delivery_report_time(services, repo, monkeypatch):
    from datetime import datetime, timezone

    from engine.integrations.forge.verified import verification_point

    context = context_for(services, repo)
    stamp = datetime.now(timezone.utc).isoformat()
    report = {"role": "assistant", "created_at": stamp, "attachments": [{"kind": "delivery_report", "tests": {
        "status": "passed", "runs": [{"source": "final", "ok": True, "passed": 3, "failed": 0,
                                      "after_last_change": True}]}}]}
    monkeypatch.setattr(services.conversations, "list_messages", lambda _id: [report])
    point = verification_point(context)
    assert point.status == "passed" and abs(point.since - time.time()) < 60


def test_read_only_or_denied_project_never_pushes_nor_opens_prs(services, repo):
    context = context_for(services, repo)
    rules = services.path_rules
    tools = {name: services.tools.get(name) for name in ("git_push", "forge_pr", "git_commit_changes", "run_shell")}
    shell_push = {"command": "git push origin fix/1-sum"}
    for name, tool in tools.items():                          # no rule: nothing refused (the dialogs still ask)
        assert not rules.check(tool, shell_push if name == "run_shell" else {"action": "create"}, context).refusal
    assert tools["git_push"].always_confirm({}, context) and tools["forge_pr"].always_confirm({}, context)
    rule = rules.add(None, "deny", str(repo), "file_write")               # read-only project
    for name, tool in tools.items():
        check = rules.check(tool, shell_push if name == "run_shell" else {"action": "create"}, context)
        assert check.refusal and "DENIES" in check.refusal, name
    assert not rules.check(services.tools.get("git_status"), {}, context).refusal      # reading still works
    rules.delete(rule.id, None)
    rules.add(None, "deny", str(repo), "all")                                   # denied project
    assert rules.check(tools["git_push"], {}, context).refusal
    assert rules.check(services.tools.get("git_status"), {}, context).refusal


def test_push_waits_for_the_dialog_and_pushes_the_committed_head(services, repo, tmp_path):
    context = context_for(services, repo)
    run(repo, "switch", "-q", "-c", "fix/1-sum")
    (repo / "app.py").write_text(FIXED)
    call(services, "git_commit_changes", {"commits": [{"message": "fix: sum", "files": ["app.py"]}]}, context)
    (repo / "app.py").write_text(FIXED + "# not committed\n")                 # a later edit is never pushed
    events = []

    async def emit(event):
        events.append(event)

    async def ask(decision: str) -> bool:
        task = asyncio.ensure_future(services.permissions.request(context.conversation_id, "git_push", {}, "push",
                                                                  emit, always_ask=True))
        await asyncio.sleep(0.05)
        services.permissions.resolve(events[-1].data["request_id"], decision)
        return await task

    assert asyncio.run(ask("deny")) is False
    assert run(tmp_path / "remote.git", "branch", "--list", "fix/1-sum") == ""
    assert asyncio.run(ask("allow_once")) is True
    done = call(services, "git_push", {}, context)
    assert done.ok, done.output
    assert run(tmp_path / "remote.git", "rev-parse", "fix/1-sum") == run(repo, "rev-parse", "HEAD")
    assert "# not committed" not in run(tmp_path / "remote.git", "show", "fix/1-sum:app.py")


def test_pr_only_from_the_pushed_head(services, repo, fake_gh):
    forge_settings(services)
    context = context_for(services, repo)
    run(repo, "switch", "-q", "-c", "fix/1-sum")
    (repo / "app.py").write_text(FIXED)
    run(repo, "commit", "-qam", "fix: sum")
    early = call(services, "forge_pr", {"action": "create", "summary": "s"}, context)
    assert not early.ok and "git_push first" in early.output
    assert call(services, "git_push", {}, context).ok
    run(repo, "commit", "-q", "--allow-empty", "-m", "chore: later")
    behind = call(services, "forge_pr", {"action": "create", "summary": "s"}, context)
    assert not behind.ok and "not pushed" in behind.output and not (fake_gh / "pr.json").exists()


def test_credentials_never_reach_outputs(services, repo):
    from engine.coding.verification.loop_hooks import mask_tool_output
    from engine.integrations.forge.base import failure_message
    from engine.security.permissions.impact import impact_for_call, zone_for
    from engine.tools.framework.base import ToolResult

    token = "ghp_" + "R8xk2Lq9Vt4Mw7Zp1Yc6Nb3Hd5Jf0Gs2Ka8E"
    run(repo, "remote", "set-url", "origin", f"https://bob:{token}@github.com/acme/proj.git")
    context = context_for(services, repo)
    run(repo, "switch", "-q", "-c", "fix/1-sum")
    impact = impact_for_call("git_push", {}, context)
    shown = repr(impact.summary(zone_for(context))) + services.tools.get("git_push").permission_summary({})
    assert token not in shown and "github.com" in shown
    for text in (failure_message("gh", ["pr", "create"], 1, "", f"HTTP 401 for {token}"),
                 f"To https://bob:{token}@github.com/acme/proj.git"):
        result = ToolResult(text)
        mask_tool_output(result)                          # every tool output, in every chat (agent loop)
        assert token not in result.output
    leaked = call(services, "git_commit_plan", {}, context)
    assert token not in leaked.output and OPENAI not in leaked.output
