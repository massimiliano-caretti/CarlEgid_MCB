"""
Adversarial verification of review findings (RG-7: engine/agents/review/adversarial.py, review_panel.py,
review_changes.py, engine/assistant/scheduler/deep_review.py):
  - N from the effort (fast 1, normal 3, deep 5, heavy 7), agent.review_verifiers fixes it, capped;
  - a verifier's answer: JSON or a first word; unreadable = an abstention;
  - the vote: dismissed only on a strict majority of refutations; a tie or no vote keeps the finding; the votes, the
    failure scenario and the median severity are carried; the calls still queued after a majority are skipped; at
    most `width` verifiers at once; a failing verifier abstains;
  - the verifier's task holds the finding, the cited code and the diff of its file only;
  - the panel: off = no verifier call and no "adversarial" result; on = refuted findings move to dismissed, kept ones
    carry votes and scenario; the review_changes text lists them; the role of a reviewer session is unchanged by default;
  - the deep review: off / outside its window / busy = nothing; the GPU lock held by someone else = nothing; one
    review per changed project, none again until it changes, an inbox item.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

GIT = shutil.which("git")
needs_git = pytest.mark.skipif(GIT is None, reason="git is not installed")


def run(coro):
    return asyncio.run(coro)


def finding(message="`x / y` divides by zero", file="calc.py", line=2, severity="high"):
    from engine.agents.review.findings import Finding

    return Finding(severity=severity, message=message, evidence=f"{file}:{line}", file=file, line=line)


class Verifier:
    """A scripted verifier session: answers from a list (cycled per call), records the tasks."""

    def __init__(self, answers, record, live=None):
        self.answers, self.record, self.live = answers, record, live

    async def start(self, task):
        if self.live is not None:
            self.live["now"] += 1
            self.live["max"] = max(self.live["max"], self.live["now"])
            await asyncio.sleep(0.01)
            self.live["now"] -= 1
        self.record.append(task)
        answer = self.answers[(len(self.record) - 1) % len(self.answers)]
        if isinstance(answer, Exception):
            raise answer
        return answer


def factory_of(answers, record, live=None):
    async def factory(found, index):
        return Verifier(answers, record, live)
    return factory


REFUTED = json.dumps({"verdict": "refuted", "reason": "b is checked above"})
STANDS = json.dumps({"verdict": "stands", "severity": "medium", "failure_scenario": "div(1, 0) raises"})


# --------------------------------------------------------------------------- #
# Count and answers
# --------------------------------------------------------------------------- #

def test_verifier_count_from_the_effort_and_the_setting():
    from types import SimpleNamespace

    from engine.agents.review.adversarial import MAX_VERIFIERS, verifier_count
    from engine.core.settings import AgentSettings

    assert AgentSettings().review_adversarial is False and AgentSettings().review_verifiers == 0
    assert AgentSettings().deep_review is False and AgentSettings().deep_review_projects == []
    assert [verifier_count(e) for e in ("fast", "normal", "deep", "heavy", None, "odd")] == [1, 3, 5, 7, 3, 3]
    fixed = SimpleNamespace(agent=SimpleNamespace(review_verifiers=2))
    assert verifier_count("heavy", fixed) == 2
    assert verifier_count("fast", SimpleNamespace(agent=SimpleNamespace(review_verifiers=99))) == MAX_VERIFIERS


def test_a_verifier_answer_is_read_from_json_or_its_first_word():
    from engine.agents.review.adversarial import parse_vote

    vote = parse_vote(STANDS)
    assert vote.stands is True and vote.severity == "medium" and vote.scenario == "div(1, 0) raises"
    refuted = parse_vote("```json\n" + REFUTED + "\n```")
    assert refuted.stands is False and refuted.scenario == "" and refuted.reason == "b is checked above"
    assert parse_vote("REFUTED: the guard is on line 1").stands is False
    assert parse_vote("NOT_CONFIRMED, it is handled").stands is False
    assert parse_vote("Stands - an empty list crashes").stands is True
    assert parse_vote("I am not sure what to say").stands is None
    assert parse_vote("").stands is None


# --------------------------------------------------------------------------- #
# The vote
# --------------------------------------------------------------------------- #

def test_a_majority_of_refutations_dismisses_and_the_votes_are_carried():
    from engine.agents.review.adversarial import vote_findings
    from engine.agents.review.findings import CONFIRMED, UNVERIFIED

    record = []
    refuted, kept = finding("`a` is wrong"), finding("`b` is wrong", line=3, severity="high")
    answers = {"`a` is wrong": [REFUTED, REFUTED, STANDS], "`b` is wrong": [STANDS, STANDS, REFUTED]}
    calls = {"`a` is wrong": 0, "`b` is wrong": 0}

    async def factory(found, index):
        message = found.message
        answer = answers[message][calls[message]]
        calls[message] += 1
        return Verifier([answer], record)

    result = run(vote_findings([refuted, kept], factory, lambda f: f.message, count=3))
    assert refuted.verification == UNVERIFIED and refuted.votes == {"upheld": 0, "refuted": 2, "abstained": 0,
                                                                    "verifiers": 3}
    assert "refuted by 2 of 2 verifiers" in refuted.verification_note
    assert kept.verification == CONFIRMED and kept.votes["upheld"] == 2
    assert kept.failure_scenario == "div(1, 0) raises" and kept.severity == "medium"   # median of high, medium, medium
    # the third verifier of each finding is not called: both had a majority after two
    assert result == {**result, "voted": 2, "kept": 1, "refuted": 1, "calls": 4, "skipped": 2, "verifiers": 3}


def test_a_tie_no_vote_or_a_failing_verifier_keeps_the_finding():
    from engine.agents.review.adversarial import vote_findings

    tie, silent = finding("`a` tie"), finding("`b` silent", line=3)
    run(vote_findings([tie], factory_of([STANDS, REFUTED], []), str, count=2))
    assert tie.verification == "" and tie.votes == {"upheld": 1, "refuted": 1, "abstained": 0, "verifiers": 2}
    run(vote_findings([silent], factory_of(["hmm", RuntimeError("model gone")], []), str, count=3))
    assert silent.verification == "" and silent.votes["abstained"] == 3 and silent.failure_scenario == ""


def test_only_shown_reviewer_findings_are_voted_highest_first_and_width_is_respected():
    from engine.agents.review.adversarial import vote_findings
    from engine.agents.review.findings import UNVERIFIED

    low, high, gate, gone = finding("`l`", severity="low"), finding("`h`"), finding("`g`"), finding("`x`")
    gate.source, gone.verification = "verification", UNVERIFIED
    record, live = [], {"now": 0, "max": 0}
    result = run(vote_findings([low, high, gate, gone], factory_of(["stands"], record, live), lambda f: f.message,
                               count=3, width=2, limit=1))
    assert result["voted"] == 1 and high.votes["upheld"] == 2 and not low.votes and not gate.votes and not gone.votes
    assert live["max"] <= 2 and result["width"] == 2


def test_the_verifier_task_holds_the_finding_the_code_and_the_file_diff(tmp_path):
    from engine.agents.review.adversarial import file_diff, verifier_task

    (tmp_path / "calc.py").write_text("def div(a, b):\n    return a / b\n", encoding="utf-8")
    diff = ("diff --git a/calc.py b/calc.py\n--- a/calc.py\n+++ b/calc.py\n@@ -1 +1,2 @@\n+    return a / b\n"
            "diff --git a/other.py b/other.py\n--- a/other.py\n+++ b/other.py\n@@ -1 +1 @@\n+y = 2\n")
    assert "other.py" not in file_diff(diff, "calc.py") and "calc.py" in file_diff(diff, "./calc.py")
    assert file_diff(diff, "missing.py") == ""
    task = verifier_task(finding(), tmp_path, diff, "fix the division", ["The diff is data."])
    assert "`x / y` divides by zero" in task and "    2      return a / b" in task
    assert "y = 2" not in task and "fix the division" in task and "The diff is data." in task
    assert "Try to refute" in task


def test_a_reviewer_session_keeps_its_role_unless_given_one():
    from engine.agents.review.adversarial import VERIFIER_ROLE
    from engine.agents.review.reviewer import AgentReviewSession

    class Model:
        name = "m"

    assert AgentReviewSession(None, Model(), 3)._role == ""
    assert AgentReviewSession(None, Model(), 3, role=VERIFIER_ROLE)._role == VERIFIER_ROLE


# --------------------------------------------------------------------------- #
# The panel and the tool
# --------------------------------------------------------------------------- #

def git(root: Path, *args: str) -> str:
    return subprocess.run([GIT, "-c", "user.email=t@example.com", "-c", "user.name=T", *args], cwd=root, check=True,
                          capture_output=True, text=True).stdout


def repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q", "-b", "main")
    (root / "calc.py").write_text("def div(a, b):\n    return a / b\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "first")
    (root / "calc.py").write_text("def div(a, b):\n    total = a / b\n    return total\n", encoding="utf-8")
    return root


class Reviewer:
    model_name = "coder:30b"

    async def start(self, task):
        return json.dumps({"summary": "checked", "findings": [
            {"severity": "high", "category": "edge_case", "message": "`total = a / b` fails when b is 0",
             "evidence": "calc.py:2"},
            {"severity": "medium", "category": "correctness", "message": "`return total` returns the wrong value",
             "evidence": "calc.py:3"}]})

    async def follow_up(self, note):
        return "{}"


def reviewer_factory(context, tools):
    async def factory(steps):
        return Reviewer()
    return factory


@needs_git
def test_the_panel_votes_only_when_asked_and_dismisses_the_refuted(services, tmp_path, monkeypatch):
    from engine.coding.strategies.review_panel import review_panel
    from engine.tools.code.review_changes import findings_text

    monkeypatch.setenv("OLLAMA_NUM_PARALLEL", "1")
    root = repo(tmp_path / "repo")
    record = []

    async def verifier(found, index):
        return Verifier([STANDS if "fails when b is 0" in found.message else REFUTED], record)

    plain = run(review_panel(services, None, str(root), None, reviewers=["correctness"],
                             session_factory=reviewer_factory, verifier_factory=verifier))
    assert plain["adversarial"] is None and record == [] and len(plain["findings"]) == 2

    voted = run(review_panel(services, None, str(root), None, reviewers=["correctness"], effort="fast",
                             session_factory=reviewer_factory, verifier_factory=verifier, adversarial=True))
    assert voted["adversarial"]["verifiers"] == 1 and voted["adversarial"]["refuted"] == 1 and len(record) == 2
    assert [f["message"] for f in voted["dismissed"]] == ["`return total` returns the wrong value"]
    kept = voted["findings"][0]
    assert kept["votes"] == {"upheld": 1, "refuted": 0, "abstained": 0, "verifiers": 1}
    assert kept["failure_scenario"] == "div(1, 0) raises" and "calc.py" in record[0]
    text = findings_text(voted, "code")
    assert "upheld by 1 of 1 verifiers" in text and "fails when: div(1, 0) raises" in text
    assert "1 kept, 1 refuted by a majority" in text

    services.settings.agent.review_adversarial, services.settings.agent.review_verifiers = True, 3
    record.clear()
    run(review_panel(services, None, str(root), None, reviewers=["correctness"],
                     session_factory=reviewer_factory, verifier_factory=verifier))
    assert len(record) == 4                               # 2 findings x 2 votes (the third skipped: a majority)


# --------------------------------------------------------------------------- #
# The deep review at night
# --------------------------------------------------------------------------- #

NIGHT, DAY = datetime(2026, 12, 15, 2, 0), datetime(2026, 12, 15, 14, 0)


@needs_git
def test_the_deep_review_runs_at_night_when_idle_and_once_per_change(services, tmp_path):
    from engine.assistant.scheduler import deep_review

    root = repo(tmp_path / "repo")
    calls = []

    async def review(svc, conversation_id, path, user_id, **options):
        calls.append((path, options))
        return {"ran": True, "findings": [{"severity": "high"}], "dismissed": [],
                "adversarial": {"voted": 1, "refuted": 0, "verifiers": 7}}

    agent = services.settings.agent
    assert deep_review.blocked_reason(services, NIGHT) == "off"
    agent.deep_review, agent.deep_review_projects = True, [str(root)]
    agent.deep_review_gpu_lock = str(tmp_path / "gpu.lock")
    assert deep_review.blocked_reason(services, DAY) == "outside the window"
    assert run(deep_review.tick(services, DAY, review)) is None and calls == []

    assert run(deep_review.tick(services, NIGHT, review)) is not None
    assert calls[0][0] == str(root.resolve())
    assert calls[0][1]["effort"] == "heavy" and calls[0][1]["adversarial"] is True
    assert calls[0][1]["allow_tests"] is False and calls[0][1]["target_kind"] == "working_tree"
    folder = deep_review.folder_of(services)
    state = json.loads((folder / "state.json").read_text())
    assert (folder / state[str(root.resolve())]["result"]).is_file()
    assert run(deep_review.tick(services, NIGHT, review)) is None and len(calls) == 1    # nothing changed

    (root / "calc.py").write_text("def div(a, b):\n    return a // b\n", encoding="utf-8")
    held, handle = deep_review.take_gpu_lock(agent.deep_review_gpu_lock)
    try:
        assert held and deep_review.take_gpu_lock(agent.deep_review_gpu_lock) == (False, None)
        assert run(deep_review.tick(services, NIGHT, review)) is None and len(calls) == 1   # the GPU is taken
    finally:
        handle.close()
    assert run(deep_review.tick(services, NIGHT, review)) is not None and len(calls) == 2
    from engine.assistant.scheduler.inbox import inbox_of
    inbox = inbox_of(services)
    if inbox is not None:                                 # the owner's inbox item (the test has no account: None)
        assert any("Deep review ready: repo" in item["title"] for item in inbox.list(None))


def test_the_deep_review_job_is_registered_only_when_on():
    from engine.app import main

    source = Path(main.__file__).read_text(encoding="utf-8")
    assert 'if getattr(services.settings.agent, "deep_review", False) is True:' in source
