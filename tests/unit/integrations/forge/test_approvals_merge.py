"""
Merges by policy after the forge watcher's review (RG-6: engine/coding/approvals/runner.py, the watcher's hook,
integrations.forge_watch.auto_merge), on a REAL local git repository and a fake forge that merges with git:
  - done when: a docs-only pull request is merged by the policy (audit row with the rule and the head commit, the
    change on main, the decision on the review draft); one touching engine/security/ is not; one changing the policy
    file is not (even when a rule would allow every path);
  - off = nothing: the setting off (the default) reads no policy and calls no forge; a repository whose policy says
    enabled: false, or has none, or a malformed one, asks (the error shown);
  - no TOCTOU: a head that moved since the review, or right before the merge, asks again; the merge is tied to the
    head commit (the fake forge refuses a moved branch, like gh --match-head-commit / GitLab sha=);
  - the policy is read from the base branch, never from the pull request;
  - the forge clients: gh pr merge --match-head-commit, GitLab sha=, the GitHub force-push events.
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest

from engine.integrations.forge.base import Check, ForgeError, PullRequest

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")

POLICY = """version: 1
enabled: true
branches: [main]
rules:
  - name: docs
    paths: ["docs/**", "*.md"]
    kinds: [md]
"""
OPEN_POLICY = POLICY.replace('paths: ["docs/**", "*.md"]', 'paths: ["**"]').replace("    kinds: [md]\n", "")
CLEAN_REVIEW = {"ran": True, "error": "", "findings": [], "dismissed": [], "summary": "ok"}


def run(coro):
    return asyncio.run(coro)


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


def make_repo(root: Path, policy: str | None = POLICY) -> Path:
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.invalid")
    git(root, "config", "user.name", "t")
    git(root, "config", "commit.gpgsign", "false")
    (root / "docs").mkdir()
    (root / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    (root / "engine" / "security").mkdir(parents=True)
    (root / "engine" / "security" / "guard.py").write_text("ALLOW = False\n", encoding="utf-8")
    if policy is not None:
        (root / ".carlegid").mkdir()
        (root / ".carlegid" / "approvals.yml").write_text(policy, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return root


def branch(repo: Path, name: str, changes: dict[str, str]) -> str:
    git(repo, "checkout", "-q", "-b", name, "main")
    for path, text in changes.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", name)
    git(repo, "checkout", "-q", "main")
    return git(repo, "rev-parse", name)


class LocalForge:
    """A forge over the local repository: PR n = a branch into main; merge = git merge, refused if the head moved."""
    pr_word = "PR"

    def __init__(self, repo: Path, prs: dict[int, str], checks=(("tests", "pass"),), force_pushed=False):
        self.repo, self.prs, self.check_states, self.forced = repo, dict(prs), list(checks), force_pushed
        self.calls: list[tuple] = []
        self.merged: dict[int, str] = {}
        self.views_before_moving: int | None = None       # pr_view calls after which the branch gets a new commit

    async def pr_view(self, number):
        self.calls.append(("view", number))
        views = sum(1 for call in self.calls if call[0] == "view")
        if self.views_before_moving is not None and views > self.views_before_moving:
            branch(self.repo, f"moved-{views}", {"docs/late.md": "late\n"})
            git(self.repo, "branch", "-f", self.prs[number], f"moved-{views}")
            self.views_before_moving = None
        state = "MERGED" if number in self.merged else "OPEN"
        return PullRequest(number, url=f"https://forge.invalid/pull/{number}", title=f"PR {number}", state=state,
                           head=self.prs[number], base="main", head_sha=git(self.repo, "rev-parse", self.prs[number]))

    async def pr_diff(self, number):
        self.calls.append(("diff", number))
        return git(self.repo, "diff", f"main...{self.prs[number]}") + "\n"

    async def checks(self, number):
        self.calls.append(("checks", number))
        return [Check(name, state) for name, state in self.check_states]

    async def force_pushed(self, number):
        self.calls.append(("force", number))
        return self.forced

    async def merge(self, number, method, head_sha=""):
        self.calls.append(("merge", number, method, head_sha))
        if head_sha and git(self.repo, "rev-parse", self.prs[number]) != head_sha:
            raise ForgeError("Head branch was modified. Review and try the merge again.")
        git(self.repo, "merge", "-q", "--no-ff", "-m", f"Merge #{number}", self.prs[number])
        self.merged[number] = head_sha
        return f"merged #{number}"


def turn_on(services, **extra):
    services.settings.integrations["forge_watch"] = {"enabled": True, "auto_merge": True, **extra}


def after_review(services, forge: LocalForge, number: int, head: str, result=None):
    from engine.coding.approvals.runner import after_review as hook

    async def client_for(path):
        return forge
    item = {"repo": str(forge.repo), "number": number, "head_sha": head}
    return run(hook(services, client_for, item, result or CLEAN_REVIEW))


def audit_rows(services):
    from engine.maintenance.audit_log import AuditLog
    return AuditLog(services.database).list(None, tool="approvals:merge")


# --------------------------------------------------------------------------- #
# Done when
# --------------------------------------------------------------------------- #

def test_a_docs_only_pr_is_merged_by_policy_and_logged_with_its_rule(services, tmp_path):
    turn_on(services)
    repo = make_repo(tmp_path / "repo")
    head = branch(repo, "docs-fix", {"docs/guide.md": "# Guide\n\nA clearer first step.\n"})
    forge = LocalForge(repo, {1: "docs-fix"})
    decision = after_review(services, forge, 1, head)
    assert decision["action"] == "merge" and decision["merged"] is True and decision["rule"] == "docs"
    assert decision["head_sha"] == head and forge.merged == {1: head}
    assert "clearer" in (repo / "docs" / "guide.md").read_text(encoding="utf-8")          # on main now
    assert ("merge", 1, "squash", head) in forge.calls
    views = [i for i, call in enumerate(forge.calls) if call[0] == "view"]
    assert len(views) == 2 and views[-1] == len(forge.calls) - 2                        # read again right before
    [row] = audit_rows(services)
    assert row["outcome"] == "ok" and row["agent"] == "approvals" and head[:12] in row["summary"]
    assert "rule 'docs'" in row["summary"] and row["decided_by"] == "policy rule docs (.carlegid/approvals.yml)"
    assert f'"head_sha": "{head}"' in row["arguments"] and '"rule": "docs"' in row["arguments"]


def test_a_pr_touching_engine_security_is_not_merged(services, tmp_path):
    turn_on(services)
    repo = make_repo(tmp_path / "repo", OPEN_POLICY)                    # even a rule allowing every path
    head = branch(repo, "loosen", {"engine/security/guard.py": "ALLOW = True\n", "docs/guide.md": "# G\n"})
    forge = LocalForge(repo, {2: "loosen"})
    decision = after_review(services, forge, 2, head)
    assert decision["action"] == "refuse" and decision["merged"] is False
    assert "engine/security/guard.py: protected path (engine/security/**)" in decision["reasons"]
    assert forge.merged == {} and not any(call[0] == "merge" for call in forge.calls) and audit_rows(services) == []
    assert (repo / "engine" / "security" / "guard.py").read_text(encoding="utf-8") == "ALLOW = False\n"


def test_a_pr_changing_the_policy_file_is_not_merged(services, tmp_path):
    turn_on(services)
    repo = make_repo(tmp_path / "repo", OPEN_POLICY)
    head = branch(repo, "policy", {".carlegid/approvals.yml": OPEN_POLICY + "max_lines: 2000\n"})
    forge = LocalForge(repo, {3: "policy"})
    decision = after_review(services, forge, 3, head)
    assert decision["action"] == "refuse" and forge.merged == {}
    assert decision["reasons"][0].startswith(".carlegid/approvals.yml: a change to the approval policy")


# --------------------------------------------------------------------------- #
# Off, opt-in per repository, errors shown
# --------------------------------------------------------------------------- #

def test_off_by_default_nothing_is_read_or_called(services, tmp_path):
    from engine.coding.approvals.runner import enabled
    from engine.core.settings import integration_options

    assert integration_options(services.settings, "forge_watch")["auto_merge"] is False and not enabled(services)
    repo = make_repo(tmp_path / "repo")
    forge = LocalForge(repo, {1: "docs"})
    branch(repo, "docs", {"docs/a.md": "a\n"})
    assert after_review(services, forge, 1, "x") is None and forge.calls == []


def test_per_repository_opt_in_missing_and_malformed_policies_ask(services, tmp_path):
    turn_on(services)
    off = make_repo(tmp_path / "off", POLICY.replace("enabled: true", "enabled: false"))
    forge = LocalForge(off, {1: "d"})
    decision = after_review(services, forge, 1, branch(off, "d", {"docs/a.md": "a\n"}))
    assert decision["action"] == "ask" and "not enabled" in decision["reasons"][0] and forge.merged == {}
    none = make_repo(tmp_path / "none", policy=None)
    decision = after_review(services, LocalForge(none, {1: "d"}), 1, branch(none, "d", {"docs/a.md": "a\n"}))
    assert decision["action"] == "ask" and "no .carlegid/approvals.yml on the base branch" in decision["reasons"][0]
    typo = make_repo(tmp_path / "typo", POLICY.replace("    kinds: [md]", "    kinds: [md]\n    path: [src]"))
    decision = after_review(services, LocalForge(typo, {1: "d"}), 1, branch(typo, "d", {"docs/a.md": "a\n"}))
    assert decision["action"] == "ask" and "rules[0]: unknown key 'path'" in decision["reasons"][0]
    assert audit_rows(services) == []


def test_the_policy_is_read_from_the_base_branch_not_from_the_pr(services, tmp_path):
    turn_on(services)
    repo = make_repo(tmp_path / "repo", POLICY.replace("enabled: true", "enabled: false"))
    head = branch(repo, "sneaky", {".carlegid/approvals.yml": POLICY, "docs/a.md": "a\n"})
    git(repo, "checkout", "-q", "sneaky")                      # even with the PR's branch checked out
    decision = after_review(services, LocalForge(repo, {4: "sneaky"}), 4, head)
    assert decision["action"] == "ask" and "not enabled" in decision["reasons"][0]


# --------------------------------------------------------------------------- #
# No TOCTOU, checks, findings, force-push
# --------------------------------------------------------------------------- #

def test_a_pr_that_moved_since_the_review_asks_again(services, tmp_path):
    turn_on(services)
    repo = make_repo(tmp_path / "repo")
    reviewed = branch(repo, "docs", {"docs/a.md": "a\n"})
    git(repo, "checkout", "-q", "docs")
    (repo / "docs" / "a.md").write_text("b\n", encoding="utf-8")
    git(repo, "commit", "-q", "-am", "newer push")
    git(repo, "checkout", "-q", "main")
    forge = LocalForge(repo, {5: "docs"})
    decision = after_review(services, forge, 5, reviewed)
    assert decision["action"] == "ask" and "moved since the review" in decision["reasons"][0] and forge.merged == {}


def test_a_pr_that_moves_right_before_the_merge_asks_again(services, tmp_path):
    turn_on(services)
    repo = make_repo(tmp_path / "repo")
    head = branch(repo, "docs", {"docs/a.md": "a\n"})
    forge = LocalForge(repo, {6: "docs"})
    forge.views_before_moving = 1                         # a push lands between the evaluation and the merge
    decision = after_review(services, forge, 6, head)
    assert decision["action"] == "ask" and "changed right before the merge" in decision["reasons"][0]
    assert forge.merged == {} and audit_rows(services) == []


def test_the_forge_refusing_a_moved_head_is_logged_and_asks(services, tmp_path):
    turn_on(services)
    repo = make_repo(tmp_path / "repo")
    head = branch(repo, "docs", {"docs/a.md": "a\n"})
    forge = LocalForge(repo, {7: "docs"})
    original = forge.merge

    async def moved_then_merge(number, method, head_sha=""):
        branch(repo, "late", {"docs/b.md": "b\n"})
        git(repo, "branch", "-f", "docs", "late")
        return await original(number, method, head_sha)
    forge.merge = moved_then_merge
    decision = after_review(services, forge, 7, head)
    assert decision["action"] == "ask" and "refused by the forge" in decision["reasons"][0] and forge.merged == {}
    [row] = audit_rows(services)
    assert row["outcome"] == "error" and "failed" in row["summary"]


@pytest.mark.parametrize("checks, forced, findings, action, reason", [
    ((("tests", "fail"),), False, [], "refuse", "failing checks: tests"),
    ((("tests", "pending"),), False, [], "ask", "checks not finished: tests"),
    ((), False, [], "ask", "no check passed on the head commit"),
    ((("tests", "pass"),), True, [], "refuse", "the branch was force-pushed"),
    ((("tests", "pass"),), None, [], "ask", "the forge could not tell whether the branch was force-pushed"),
    ((("tests", "pass"),), False, [{"severity": "low", "message": "typo in a link", "votes": {"upheld": 3}}],
     "refuse", "1 review finding(s) upheld by the verifiers: typo in a link"),
])
def test_checks_force_pushes_and_upheld_findings(services, tmp_path, checks, forced, findings, action, reason):
    turn_on(services)
    repo = make_repo(tmp_path / "repo")
    head = branch(repo, "docs", {"docs/a.md": "a\n"})
    forge = LocalForge(repo, {8: "docs"}, checks=checks, force_pushed=forced)
    decision = after_review(services, forge, 8, head, {**CLEAN_REVIEW, "findings": findings})
    assert decision["action"] == action and reason in decision["reasons"] and forge.merged == {}


def test_a_failure_while_checking_is_an_ask_never_a_crash(services, tmp_path):
    turn_on(services)
    repo = make_repo(tmp_path / "repo")
    forge = LocalForge(repo, {9: "missing-branch"})
    decision = after_review(services, forge, 9, "f" * 40)
    assert decision["action"] == "ask" and "could not be checked" in decision["reasons"][0]


# --------------------------------------------------------------------------- #
# Through the watcher
# --------------------------------------------------------------------------- #

def test_the_watcher_merges_after_its_review_and_keeps_the_decision_on_the_draft(services, tmp_path):
    from engine.integrations.forge.watcher import ForgeWatcher, watch_store

    turn_on(services)
    repo = make_repo(tmp_path / "repo")
    head = branch(repo, "docs", {"docs/guide.md": "# Guide\n\nMore.\n"})
    forge = LocalForge(repo, {10: "docs"})

    async def client_for(path):
        return forge

    async def review(services_, conversation_id, path, user_id, **kwargs):
        return {**CLEAN_REVIEW, "target": {"kind": "pr", "note": ""}, "model": "m", "seconds": 0.1}

    async def pr_list_open(limit):
        return [await forge.pr_view(10)]
    forge.pr_list_open = pr_list_open
    watch_store(services).add_repo(str(repo), None, "github")
    services.residency = type("Idle", (), {"is_idle": lambda self: True})()
    watcher = ForgeWatcher(services, client_factory=client_for, review=review, clock=lambda: 10_000.0)
    run(watcher.tick(wait=True))
    [draft] = watch_store(services).drafts()
    assert draft["head_sha"] == head and draft["approval"]["merged"] is True and draft["approval"]["rule"] == "docs"
    assert forge.merged == {10: head}
    services.settings.integrations["forge_watch"]["auto_merge"] = False      # off: the draft carries no decision
    second = branch(repo, "docs2", {"docs/two.md": "two\n"})
    forge.prs[11] = "docs2"

    async def list_second(limit):
        return [await forge.pr_view(11)]
    forge.pr_list_open = list_second
    run(watcher.poll(force=True))
    run(watcher.tick(wait=True))
    newest = watch_store(services).drafts()[0]
    assert newest["head_sha"] == second and newest["approval"] is None and 11 not in forge.merged


# --------------------------------------------------------------------------- #
# The forge clients
# --------------------------------------------------------------------------- #

def test_the_clients_tie_the_merge_to_the_head_and_read_force_pushes(tmp_path):
    from engine.integrations.forge.github import GitHubClient
    from engine.integrations.forge.gitlab import GitLabClient

    github, calls = GitHubClient(tmp_path, "gh"), []

    async def gh_run(*args, **kwargs):
        calls.append(args)
        return '[{"event": "committed"}, {"event": "head_ref_force_pushed"}]' if args[0] == "api" else "done"
    github.run = gh_run
    run(github.merge(3, "squash", head_sha="abc123"))
    run(github.merge(4, "merge"))
    assert calls[0] == ("pr", "merge", "3", "--squash", "--match-head-commit", "abc123")
    assert calls[1] == ("pr", "merge", "4", "--merge")                         # a merge asked in the chat: as before
    assert run(github.force_pushed(3)) is True
    assert calls[-1] == ("api", "repos/{owner}/{repo}/issues/3/timeline?per_page=100")

    async def quiet(*args, **kwargs):
        return '[{"event": "committed"}]'
    github.run = quiet
    assert run(github.force_pushed(3)) is False

    gitlab, fields = GitLabClient(tmp_path, "glab"), []

    async def api(path, *values, method="GET", file_fields=()):
        fields.append((path, values, method))
        return {"web_url": "https://gitlab.invalid/mr/5"}
    gitlab.api = api
    run(gitlab.merge(5, "squash", head_sha="def456"))
    assert fields == [("projects/:id/merge_requests/5/merge", ("squash=true", "sha=def456"), "PUT")]
    assert run(gitlab.force_pushed(5)) is None                                 # cannot tell: a policy merge asks
