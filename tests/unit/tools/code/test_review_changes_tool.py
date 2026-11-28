"""
review_changes (engine/tools/code/review_changes.py): the review / security review of the slash commands as a tool
the model calls mid-turn, and the repo-wide security scan (engine/coding/strategies/repo_security_scan.py).
  - targets: working (uncommitted), branch (the checked-out one against its base), commit:<sha>, repo; bad ones
    refused; repo only with kind security;
  - read-only: nothing edited, the reviewers get no run_tests, no model-queue ticket of its own (the turn's covers it);
  - the model reads prioritised findings (file:line, severity, why, fix) and the chat gets the dialog's card;
  - kind security: the security reviewer plus the scanners (faked here); repo: every file scanned, findings
    deduplicated, ranked, capped per rule, a fix each, nothing changed;
  - registered: policy auto, feature coding, keyword-only (offered for review / security / audit requests only);
  - a real ChatRunner turn calls it and a second turn works.
"""

from __future__ import annotations

import asyncio
import shutil

import pytest

from engine.coding.verification.security.outcome import SecurityOutcome
from engine.coding.verification.security.sast import SastIssue
from engine.tools.code.review_changes import ReviewChangesTool, findings_text, parse_target
from engine.tools.framework.base import ToolContext
from tests.unit.coding.strategies.test_review_panel import FakeSession, answer, git, repo, write

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

CALC = "def div(a, b):\n    return a / b\n"
CALC_FIXED = "def div(a, b):\n    total = a / b\n    return total\n"
DIVIDE_BY_ZERO = answer({"severity": "high", "category": "edge_case", "message": "`a / b` divides by zero when b is 0",
                         "evidence": "calc.py:2"})


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

class ConfirmingSession(FakeSession):
    """A reviewer session whose re-check confirms its findings."""

    async def ask(self, request, max_answer_tokens=600):
        return "CONFIRMED: the code divides without a check"


def context_for(services, root, **extra) -> ToolContext:
    conversation = services.conversations.create_conversation()
    services.conversations.update_conversation(conversation["id"], code_folder=str(root))

    async def emit(event):
        pass

    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=root, **extra)


def call(context, **arguments):
    return asyncio.run(ReviewChangesTool().run(arguments, context))


@pytest.fixture()
def reviewers(monkeypatch):
    """The reviewer sessions faked (the answer by focus), the tools they were offered recorded; no queue ticket."""
    from engine.agents.review import reviewer
    from engine.llm.catalogue import model_queue

    seen = {"record": [], "tools": [], "answers": {"CORRECTNESS reviewer": DIVIDE_BY_ZERO}, "tickets": 0}
    acquire = model_queue.ModelQueue.acquire

    def factory(context, tools):
        seen["tools"].append(tools)

        async def session(steps):
            return ConfirmingSession(seen["answers"], seen["record"])
        return session

    async def counted(self, *args, **kwargs):
        seen["tickets"] += 1
        return await acquire(self, *args, **kwargs)

    monkeypatch.setattr(reviewer, "default_session_factory", factory)
    monkeypatch.setattr(model_queue.ModelQueue, "acquire", counted)
    return seen


def fake_scanner(monkeypatch, issues_by_file: dict[str, list[tuple[str, int, str]]], calls: list | None = None):
    """The security gate's check replaced: SAST issues (rule, line, severity) for the files it is given."""
    from engine.coding.verification.security.gate import SecurityGate

    async def check(self, changes, *, allowance=None, charge=None):
        if calls is not None:
            calls.append((self.level, list(changes)))
        outcome = SecurityOutcome()
        outcome.mark("fake-sast")
        for relative in changes:
            for rule, line, severity in issues_by_file.get(relative, []):
                outcome.sast.append(SastIssue("builtin", rule, relative, line, severity, f"{rule} problem here"))
        return outcome

    monkeypatch.setattr(SecurityGate, "check", check)


# --------------------------------------------------------------------------- #
# Arguments
# --------------------------------------------------------------------------- #

def test_targets_are_parsed_and_bad_ones_refused():
    assert parse_target(None) == ("working_tree", "")
    assert parse_target("uncommitted") == ("working_tree", "")
    assert parse_target("branch") == ("branch", "")
    assert parse_target("commit:abc123") == ("commit", "abc123")
    assert parse_target("repo") == ("repo", "")
    for bad in ("commit:", "main", "../x"):
        with pytest.raises(ValueError):
            parse_target(bad)


def test_bad_kind_and_repo_code_review_are_refused(services, tmp_path, reviewers):
    root = repo(tmp_path / "repo", {"calc.py": CALC})
    context = context_for(services, root)
    assert not call(context, kind="style").ok
    refused = call(context, target="repo", kind="code")
    assert not refused.ok and "kind security" in refused.output
    assert "unknown target" in call(context, target="main").output


# --------------------------------------------------------------------------- #
# Code review: working tree, commit, branch
# --------------------------------------------------------------------------- #

def test_working_tree_review_gives_ranked_findings_and_the_card(services, tmp_path, reviewers):
    root = repo(tmp_path / "repo", {"calc.py": CALC})
    write(root, {"calc.py": CALC_FIXED})
    result = call(context_for(services, root))
    assert result.ok
    assert "Review of the uncommitted changes (code: correctness, security, simplification" in result.output
    assert "1. [high, " in result.output and "calc.py:2 - `a / b` divides by zero" in result.output
    assert "   fix: " in result.output and "Nothing was changed" in result.output
    card = result.cards[0]
    assert card["kind"] == "review" and card["review_kind"] == "code" and card["ran"]
    assert card["findings"][0]["fix_prompt"].startswith("Fix this problem found by the review")
    assert all("run_tests" not in tools for tools in reviewers["tools"])              # no code runs
    assert reviewers["tickets"] == 0                       # the running turn's model-queue ticket covers the review
    assert (root / "calc.py").read_text() == CALC_FIXED                                 # nothing edited


def test_commit_and_branch_targets(services, tmp_path, reviewers):
    root = repo(tmp_path / "repo", {"calc.py": CALC})
    git(root, "checkout", "-q", "-b", "feature")
    write(root, {"calc.py": CALC_FIXED})
    git(root, "commit", "-q", "-am", "feature")
    sha = git(root, "rev-parse", "HEAD").strip()
    context = context_for(services, root)
    by_commit = call(context, target=f"commit:{sha}")
    assert by_commit.ok and f"Review of the commit {sha[:12]}" in by_commit.output
    assert "divides by zero" in by_commit.output
    by_branch = call(context, target="branch")
    assert by_branch.ok and "Review of the branch feature against main" in by_branch.output
    assert by_branch.cards[0]["target"]["on_disk"] is True
    root_commit = git(root, "rev-list", "--max-parents=0", "HEAD").strip()
    assert "no parent" in call(context, target=f"commit:{root_commit}").output
    git(root, "checkout", "-q", "--detach")
    assert "detached HEAD" in call(context, target="branch").output


def test_nothing_to_review_is_said(services, tmp_path, reviewers):
    root = repo(tmp_path / "repo", {"calc.py": CALC})
    result = call(context_for(services, root))
    assert result.ok and "Nothing to review in the uncommitted changes" in result.output
    assert reviewers["record"] == []


# --------------------------------------------------------------------------- #
# Security: the security reviewer plus the scanners; the whole project
# --------------------------------------------------------------------------- #

def test_security_review_runs_the_security_reviewer_and_the_scanners(services, tmp_path, reviewers, monkeypatch):
    root = repo(tmp_path / "repo", {"calc.py": CALC})
    write(root, {"run.py": "import os\nos.system(input())\n"})
    fake_scanner(monkeypatch, {"run.py": [("B605", 2, "high")]})
    result = call(context_for(services, root), kind="security")
    assert result.ok and "(security: security," in result.output
    assert len(reviewers["record"]) == 1 and "SECURITY reviewer" in reviewers["record"][0]
    assert "run.py:2 - [builtin B605] B605 problem here" in result.output
    row = result.cards[0]["findings"][0]
    assert row["source"] == "security_gate" and row["verification"] == "confirmed"


def test_repo_scan_dedupes_ranks_caps_and_suggests_a_fix(services, tmp_path, monkeypatch):
    from engine.coding.strategies import repo_security_scan as S

    files = {f"src/m{i}.py": "x = 1\n" for i in range(8)}
    files.update({"requirements.txt": "flask==0.1\n", "logo.png": "not really", "README.md": "# r\n"})
    root = repo(tmp_path / "repo", files)
    issues = {f"src/m{i}.py": [("B602", 1, "medium"), ("B602", 1, "medium")] for i in range(8)}
    issues["src/m0.py"] = [("SQLI", 3, "high")]
    calls: list = []
    fake_scanner(monkeypatch, issues, calls)
    result = call(context_for(services, root), target="repo", kind="security")
    assert result.ok
    card = result.cards[0]
    findings = card["findings"]
    assert findings[0]["severity"] == "high" and findings[0]["file"].endswith("src/m0.py")       # ranked
    assert sum("B602" in row["message"] for row in findings) == S.MAX_PER_RULE                   # capped per rule
    assert card["triage"] == {"found": 15, "duplicates": 7, "capped": 2}
    assert all(row["remedy"] and row["fix_prompt"] for row in findings)                          # a fix each
    assert "Triage: 15 found, 7 duplicates merged, 2 beyond the cap" in result.output
    level, scanned = calls[0]
    assert level == "thorough" and scanned[0] == "requirements.txt" and "logo.png" not in scanned  # manifests first
    assert (root / "src" / "m0.py").read_text() == "x = 1\n"                                    # never auto-fixed


def test_repo_scan_batches_the_files_and_a_broken_scanner_is_reported(services, tmp_path, monkeypatch):
    from engine.coding.strategies import repo_security_scan as S
    from engine.coding.verification.security import common

    monkeypatch.setattr(common, "MAX_FILES", 2)
    root = repo(tmp_path / "repo", {f"f{i}.py": "x = 1\n" for i in range(5)})
    levels: list = []

    class Gate:
        def __init__(self, level):
            self.level = level

        async def check(self, changes, allowance=None):
            levels.append((self.level, len(changes)))
            if len(levels) == 2:
                raise RuntimeError("scanner crashed")
            return SecurityOutcome()

    result = asyncio.run(S.scan_repo(services, root, gate_factory=lambda services, root, work, level: Gate(level)))
    assert levels == [("thorough", 2), ("standard", 2), ("standard", 1)]
    assert result["ran"] and result["files"] == 5 and result["findings"] == []
    assert any("scanner crashed" in item["why"] for item in result["security"]["not_run"])


def test_findings_text_of_a_target_not_on_disk():
    text = findings_text({"ran": True, "root": "/p", "seconds": 1, "target": {"label": "branch x", "on_disk": False},
                          "findings": [{"severity": "low", "file": "/p/a.py", "line": 4, "message": "m",
                                        "category": "simplification", "verification": ""}]}, "code")
    assert "1. [low, not checked] a.py:4 - m" in text and "check it out before fixing" in text
    assert "simpler equivalent" in text


# --------------------------------------------------------------------------- #
# Registration and selection
# --------------------------------------------------------------------------- #

def test_registered_read_only_auto_coding_keyword_only(services):
    from engine.agents.tool_choice.tool_selector.keywords import keyword_tool_names
    from engine.tools.framework.catalogue import feature_of

    tool = services.tools.get("review_changes")
    assert tool is not None and tool.read_only and tool.keyword_only and tool.owner_only
    assert services.permissions.policy_for("review_changes") == "auto"
    assert feature_of(tool) == "coding"
    for request in ("review my changes", "do a security audit of the repo", "fai una revisione della sicurezza",
                    "revue de code", "セキュリティ"):
        assert "review_changes" in keyword_tool_names(request.lower()), request
    assert "review_changes" not in keyword_tool_names("add a docstring to calc.py")


# --------------------------------------------------------------------------- #
# Through the real ChatRunner: the model reviews, then fixes with the edit tools; a second turn works
# --------------------------------------------------------------------------- #

def test_chat_turn_calls_review_changes_then_a_second_turn(services, tmp_path, reviewers):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call as model_call, runner_with_small_model
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    root = repo(tmp_path / "repo", {"calc.py": CALC})
    write(root, {"calc.py": CALC_FIXED})
    runner, fake, _ = runner_with_small_model(services, root, enabled=False)
    services.settings.agent.harness_delegation = "off"

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("read_file", "review_changes")]

    services.tool_selector.select = select
    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(root))
    fake.scripts = [model_call("review_changes", target="working"),
                    {"message": {"content": "The review found a division by zero at calc.py:2."}, "done": True}]
    events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=conversation["id"], message="Review my uncommitted changes", model=MODEL, language="en",
        verification="off"))))
    result = next(e for e in events if e.get("type") == "tool_result" and e["name"] == "review_changes")
    assert result["ok"] and "divides by zero" in result["output"]
    assert not any(e.get("type") == "permission_request" for e in events)               # read-only: policy auto
    assert reviewers["tickets"] == 1                        # the turn's own ticket only: no second one, no deadlock
    cards = [e["file"] for e in events if e.get("type") == "attachment" and e["file"].get("kind") == "review"]
    assert cards and cards[0]["findings"][0]["severity"] == "high"
    stored = [a for m in services.conversations.list_messages(conversation["id"]) for a in (m.get("attachments") or [])]
    assert any(a.get("kind") == "review" for a in stored)                               # the card survives a reload
    fake.scripts = [{"message": {"content": "Yes, calc.py still divides without a check."}, "done": True}]
    second = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=conversation["id"], message="Is it still there?", model=MODEL, language="en",
        verification="off"))))
    assert any(e.get("type") == "done" for e in second)
    assert services.conversations.list_messages(conversation["id"])[-1]["content"].startswith("Yes, calc.py")
