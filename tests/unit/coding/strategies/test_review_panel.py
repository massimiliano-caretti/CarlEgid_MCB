"""
Reviews on demand with several reviewers (engine/coding/strategies/review_panel.py, review_targets.py, the extended
POST /api/editor/review-diff):
  - targets: the uncommitted changes, a branch (checked out or not: a temporary copy of its files, removed after),
    a pull request (local head = like a branch; otherwise the forge's diff); refs validated;
  - reviewers: one session per focus, findings re-checked (refuted ones dismissed), merged, ranked, a fix message
    for the code on disk only; the security gate's findings; run_tests never offered for a pull request;
  - adaptive width: one at a time unless the server has free slots and no other turn runs; the model-queue ticket
    is released;
  - off = unchanged: the reviewer's task without a focus is the same text, the plain route keeps its answer;
  - access: owner only, own chats only (a network user gets 403).
"""

from __future__ import annotations

import asyncio
import importlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

GIT = shutil.which("git")
needs_git = pytest.mark.skipif(GIT is None, reason="git is not installed")
LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)
AWS_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"


def run(coro):
    return asyncio.run(coro)


def git(root: Path, *args: str) -> str:
    return subprocess.run([GIT, "-c", "user.email=t@example.com", "-c", "user.name=T", *args], cwd=root, check=True,
                          capture_output=True, text=True).stdout


def write(root: Path, files: dict[str, str]) -> None:
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def repo(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q", "-b", "main")
    write(root, files)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "first")
    return root


def answer(*findings) -> str:
    return json.dumps({"summary": "checked", "findings": list(findings)})


class FakeSession:
    """A reviewer session: the answer depends on the focus written in the task."""

    def __init__(self, answers: dict[str, str], record: list):
        self.answers, self.record = answers, record
        self.model_name = "coder:30b"

    async def start(self, task):
        self.record.append(task)
        for marker, text in self.answers.items():
            if marker in task:
                return text
        return answer()

    async def follow_up(self, note):
        return answer()

    async def ask(self, request, max_answer_tokens=600):
        return "NOT_CONFIRMED: the code handles it"


def fake_factory(answers: dict[str, str], record: list, tools_seen: list | None = None):
    def make(context, tools):
        if tools_seen is not None:
            tools_seen.append(tools)

        async def factory(steps):
            return FakeSession(answers, record)
        return factory
    return make


@pytest.fixture()
def api(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL) as client:
        client.services = application.state.services
        client.app = application
        yield client


# --------------------------------------------------------------------------- #
# Off = unchanged
# --------------------------------------------------------------------------- #

def test_the_reviewer_task_without_a_focus_is_unchanged():
    from engine.agents.review.reviewer import ReviewInputs, review_task

    plain = review_task(ReviewInputs("fix it", "+x = 1"))
    assert "Focus of this review" not in plain
    assert plain.endswith("Review these changes now. Final answer: ONLY the JSON object.")
    focused = review_task(ReviewInputs("fix it", "+x = 1", focus="SECURITY only"))
    assert "## Focus of this review\nSECURITY only" in focused
    assert focused.replace("## Focus of this review\nSECURITY only\n\n", "") == plain


def test_settings_defaults():
    from engine.core.settings import AgentSettings

    agent = AgentSettings()
    assert agent.review_on_demand_reviewers == ["correctness", "security", "simplification"]
    assert agent.review_on_demand_parallel == "auto"


# --------------------------------------------------------------------------- #
# Reviewers, width, ranking
# --------------------------------------------------------------------------- #

def test_reviewer_names_and_adaptive_width(services, monkeypatch):
    from engine.coding.strategies import review_panel as P
    from engine.coding.strategies.review_on_demand import ReviewOnDemandError
    from engine.llm.catalogue.model_queue import queue_for

    assert P.reviewer_names(None, services.settings) == ["correctness", "security", "simplification"]
    assert P.reviewer_names(["Security", "security", "bogus"], services.settings) == ["security"]
    with pytest.raises(ReviewOnDemandError):
        P.reviewer_names(["bogus"], services.settings)

    monkeypatch.setenv("OLLAMA_NUM_PARALLEL", "1")
    assert P.parallel_reviewers(services, "m", 3) == 1                  # one request slot: one after the other
    monkeypatch.setenv("OLLAMA_NUM_PARALLEL", "4")
    assert P.parallel_reviewers(services, "m", 3) == 3
    services.settings.agent.review_on_demand_parallel = "2"
    assert P.parallel_reviewers(services, "m", 3) == 2                  # the setting caps it
    services.settings.agent.review_on_demand_parallel = "auto"
    queue_for(services)._active.append(object())                       # another turn is running
    assert P.parallel_reviewers(services, "m", 3) == 1
    queue_for(services)._active.clear()


def test_the_same_problem_from_two_reviewers_is_one_finding_and_ranking():
    from engine.coding.strategies.review_panel import rank

    def row(severity, message, reviewer, line=3, verification=""):
        return {"severity": severity, "message": message, "file": "/p/a.py", "line": line, "reviewers": [reviewer],
                "verification": verification, "verification_note": ""}

    ranked = rank([row("low", "loop could use sum", "simplification", 9),
                   row("medium", "user input reaches the shell command unquoted", "correctness"),
                   row("high", "user input reaches shell command unquoted here", "security", verification="confirmed"),
                   row("high", "crash on empty list", "correctness", 5)])
    assert [r["severity"] for r in ranked] == ["high", "high", "low"]
    merged = ranked[0]
    assert merged["reviewers"] == ["correctness", "security"] and merged["verification"] == "confirmed"
    assert ranked[1]["message"] == "crash on empty list"                # confirmed before not checked


# --------------------------------------------------------------------------- #
# Targets
# --------------------------------------------------------------------------- #

@needs_git
def test_branch_targets_and_ref_validation(tmp_path):
    from engine.coding.strategies import review_targets as T
    from engine.coding.strategies.review_on_demand import ReviewOnDemandError

    root = repo(tmp_path / "repo", {"calc.py": "def div(a, b):\n    return a / b\n"})
    git(root, "checkout", "-q", "-b", "feature")
    write(root, {"calc.py": "def div(a, b):\n    if b == 0:\n        return None\n    return a / b\n", "new.py": "X = 1\n"})
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "feature")
    git(root, "checkout", "-q", "main")

    target = run(T.resolve_target(root, "branch", "feature", None, 100_000))
    try:
        assert target.label == "branch feature against main" and not target.on_disk
        assert "+    if b == 0:" in target.diff and "new.py" in target.diff
        assert target.changes == {"calc.py": "def div(a, b):\n    return a / b\n", "new.py": None}
        copy = target.files_root
        assert copy != root and (copy / "calc.py").read_text().count("\n") == 4      # the reviewed version
        assert (root / "calc.py").read_text().count("\n") == 2                       # the project is untouched
    finally:
        target.close()
    assert not copy.exists()

    git(root, "checkout", "-q", "feature")
    checked_out = run(T.resolve_target(root, "branch", "feature", "main", 100_000))
    assert checked_out.on_disk and checked_out.files_root == root and checked_out._temporary is None

    for bad in ("-rf", "--output=/tmp/x", "a..b", "x y"):
        with pytest.raises(ReviewOnDemandError) as error:
            run(T.resolve_target(root, "branch", bad, None, 100_000))
        assert error.value.status == 400
    with pytest.raises(ReviewOnDemandError) as error:
        run(T.resolve_target(root, "branch", "missing", None, 100_000))
    assert error.value.status == 404
    with pytest.raises(ReviewOnDemandError):
        run(T.resolve_target(root, "branch", "feature", "--exec=x", 100_000))
    with pytest.raises(ReviewOnDemandError):
        run(T.resolve_target(root, "elsewhere", "feature", None, 100_000))


@needs_git
def test_pull_request_targets_through_the_forge(tmp_path, monkeypatch):
    from engine.coding.strategies import review_targets as T
    detect = importlib.import_module("engine.integrations.forge.detect")
    from engine.integrations.forge.base import PullRequest

    root = repo(tmp_path / "repo", {"a.py": "A = 1\n"})
    git(root, "checkout", "-q", "-b", "contrib")
    write(root, {"a.py": "A = 2\n"})
    git(root, "commit", "-q", "-am", "pr")
    head = git(root, "rev-parse", "HEAD").strip()
    git(root, "checkout", "-q", "main")

    class FakeClient:
        pr_word = "PR"

        def __init__(self, sha):
            self.sha = sha

        async def pr_view(self, number):
            return PullRequest(number, title="Bump A", base="main", head="contrib", head_sha=self.sha)

        async def pr_diff(self, number):
            return "diff --git a/a.py b/a.py\n-A = 1\n+A = 3\n"

    monkeypatch.setattr(detect, "client_for", lambda repo, settings, remote: FakeClient(head))
    local = run(T.resolve_target(root, "pr", "#7", None, 100_000))
    try:
        assert local.untrusted and local.label == "PR #7 (Bump A)" and "+A = 2" in local.diff and not local.on_disk
    finally:
        local.close()

    monkeypatch.setattr(detect, "client_for", lambda repo, settings, remote: FakeClient("f" * 40))
    remote = run(T.resolve_target(root, "pr", "7", None, 100_000))
    assert "+A = 3" in remote.diff and remote.files_root is None and "not in the local repository" in remote.note
    with pytest.raises(Exception):
        run(T.resolve_target(root, "pr", "seven", None, 100_000))


def test_forge_clients_read_the_diff_of_a_pull_request(tmp_path):
    from engine.integrations.forge.github import GitHubClient
    from engine.integrations.forge.gitlab import GitLabClient

    calls = []

    async def fake_run(self, *args, **kwargs):
        calls.append(args)
        return "diff"

    for cls in (GitHubClient, GitLabClient):
        client = cls(tmp_path, "cli")
        client.run = fake_run.__get__(client)
        assert run(client.pr_diff(12)) == "diff"
    assert calls == [("pr", "diff", "12", "--color", "never"), ("mr", "diff", "12", "--color", "never")]


# --------------------------------------------------------------------------- #
# The panel
# --------------------------------------------------------------------------- #

@needs_git
def test_the_panel_verifies_ranks_and_offers_fixes_for_the_uncommitted_changes(services, tmp_path, monkeypatch):
    from engine.coding.strategies.review_panel import review_panel
    from engine.llm.catalogue.model_queue import queue_for

    monkeypatch.setenv("OLLAMA_NUM_PARALLEL", "1")
    root = repo(tmp_path / "repo", {"calc.py": "def div(a, b):\n    return a / b\n"})
    write(root, {"calc.py": "def div(a, b):\n    total = a / b\n    return total\n",
                 "keys.py": f'AWS = "{AWS_KEY}"\n'})
    answers = {
        "CORRECTNESS reviewer": answer(
            {"severity": "high", "category": "edge_case", "message": "`total = a / b` divides by zero when b is 0",
             "evidence": "calc.py:2"},
            {"severity": "high", "category": "correctness", "message": "`missing_function()` is never defined",
             "evidence": "calc.py:2"}),
        "SIMPLIFICATION reviewer": answer(
            {"severity": "low", "category": "simplification", "message": "`return total` is not needed: return a / b directly",
             "evidence": "calc.py:3"}),
    }
    record, tools_seen = [], []
    result = run(review_panel(services, None, str(root), None, session_factory=fake_factory(answers, record, tools_seen)))

    assert result["ran"] and result["target"]["kind"] == "working_tree" and result["target"]["on_disk"]
    assert [r["name"] for r in result["reviewers"]] == ["correctness", "security", "simplification"]
    assert result["parallel"] == 1 and len(record) == 3
    assert all("run_tests" in tools for tools in tools_seen)
    messages = [f["message"] for f in result["findings"]]
    assert "`missing_function()` is never defined" not in messages      # refuted by the re-check
    assert [f["message"] for f in result["dismissed"]] == ["`missing_function()` is never defined"]
    first = result["findings"][0]
    assert first["severity"] == "high" and first["verification"] == "confirmed" and first["reviewers"] == ["correctness"]
    assert first["file"] == str(root / "calc.py") and "Location: " in first["fix_prompt"]
    secret = [f for f in result["findings"] if f["source"] == "security_gate"]
    assert secret and secret[0]["severity"] == "high" and AWS_KEY not in secret[0]["message"]
    assert result["findings"][-1]["category"] == "simplification"
    assert result["findings"][-1]["verification"] == "confirmed"         # low: the deterministic check only
    assert {d["file"] for d in result["diagnostics"]} >= {str(root / "calc.py")}
    assert "secrets" in result["security"]["checked"]
    assert queue_for(services).snapshot()["running"] == []               # the ticket is released
    assert (root / "calc.py").read_text().startswith("def div(a, b):\n    total")   # nothing changed


@needs_git
def test_a_branch_not_checked_out_has_no_fix_and_a_pr_never_runs_tests(services, tmp_path, monkeypatch):
    from engine.coding.strategies import review_panel as P
    detect = importlib.import_module("engine.integrations.forge.detect")
    from engine.integrations.forge.base import PullRequest

    root = repo(tmp_path / "repo", {"calc.py": "def div(a, b):\n    return a / b\n"})
    git(root, "checkout", "-q", "-b", "feature")
    write(root, {"calc.py": "def div(a, b):\n    if b == 0:\n        return None\n    return a / b\n"})
    git(root, "commit", "-q", "-am", "feature")
    head = git(root, "rev-parse", "HEAD").strip()
    git(root, "checkout", "-q", "main")
    answers = {"CORRECTNESS reviewer": answer(
        {"severity": "medium", "category": "correctness", "message": "`return None` hides the error from callers",
         "evidence": "calc.py:3"})}
    record, tools_seen = [], []
    result = run(P.review_panel(services, None, str(root), None, target_kind="branch", ref="feature",
                                reviewers=["correctness"], session_factory=fake_factory(answers, record, tools_seen)))
    [finding] = result["findings"]
    assert finding["verification"] == "confirmed"                         # read in the branch's version of calc.py
    assert finding["fix_prompt"] == "" and result["diagnostics"] == [] and not result["target"]["on_disk"]
    assert P.NOT_ON_DISK_NOTE in record[0] and "run_tests" in tools_seen[0]
    assert result["security"] is None

    class FakeClient:
        pr_word = "PR"

        async def pr_view(self, number):
            return PullRequest(number, base="main", head_sha=head)

    monkeypatch.setattr(detect, "client_for", lambda repo, settings, remote: FakeClient())
    record.clear()
    tools_seen.clear()
    result = run(P.review_panel(services, None, str(root), None, target_kind="pr", ref="3", reviewers=["security"],
                                session_factory=fake_factory({}, record, tools_seen)))
    assert result["ran"] and "run_tests" not in tools_seen[0] and P.UNTRUSTED_NOTE in record[0]


@needs_git
def test_a_chat_on_auto_is_reviewed_with_a_real_model(services, tmp_path, monkeypatch):
    """A chat on Auto ("auto" names no model): the reviewers of /review, /review-branch and /security-review run on
    the chat's real model (here the default one), never on "auto" (2026-12-01: every reviewer failed with "no model
    with tool support for the reviewer" on the default Auto)."""
    from engine.agents.review import reviewer
    from engine.coding.strategies.review_on_demand import review_working_tree
    from engine.coding.strategies.review_panel import review_panel

    root = repo(tmp_path / "repo", {"calc.py": "def div(a, b):\n    return a / b\n"})
    write(root, {"calc.py": "def div(a, b):\n    return a // b\n"})
    conversation = services.conversations.create_conversation(model="auto")
    services.conversations.update_conversation(conversation["id"], code_folder=str(root))
    seen = []

    def make(context, tools=None):
        seen.append(context.model_name)
        return fake_factory({}, [])(context, tools)

    run(review_panel(services, conversation["id"], None, None, reviewers=["correctness"], session_factory=make))
    monkeypatch.setattr(reviewer, "default_session_factory", make)
    run(review_working_tree(services, conversation["id"], None, None))
    assert seen == [services.settings.ollama.default_model] * 2


@needs_git
def test_nothing_to_review(services, tmp_path):
    from engine.coding.strategies.review_panel import review_panel

    root = repo(tmp_path / "repo", {"a.py": "x = 1\n"})
    git(root, "branch", "same")
    result = run(review_panel(services, None, str(root), None, target_kind="branch", ref="same",
                              session_factory=fake_factory({}, [])))
    assert result["ran"] is False and result["findings"] == [] and "Nothing to review" in result["summary"]


def test_the_reviewer_session_asks_on_its_own_conversation():
    from engine.agents.review.reviewer import AgentReviewSession

    class Loop:
        async def side_query(self, request, max_answer_tokens=600):
            return f"{request}:{max_answer_tokens}"

    session = AgentReviewSession.__new__(AgentReviewSession)
    session._loop = None
    assert run(session.ask("q")) == ""
    session._loop = Loop()
    assert run(session.ask("q", max_answer_tokens=80)) == "q:80"


# --------------------------------------------------------------------------- #
# Route
# --------------------------------------------------------------------------- #

@needs_git
def test_route_owner_only_own_chats_and_plain_route_unchanged(api, tmp_path):
    services = api.services
    assert "review_panel" in api.get("/api/editor/capabilities").json()["features"]
    root = repo(tmp_path / "repo", {"a.py": "x = 1\n"})
    git(root, "branch", "same")
    chat = services.conversations.create_conversation()
    services.conversations.update_conversation(chat["id"], code_folder=str(root))

    body = api.post("/api/editor/review-diff", json={"conversation_id": chat["id"], "target": "branch", "ref": "same"}).json()
    assert body["ran"] is False and body["target"]["kind"] == "branch"
    plain = api.post("/api/editor/review-diff", json={"conversation_id": chat["id"]}).json()
    assert "target" not in plain and plain["ran"] is False                # the plain review as before
    assert api.post("/api/editor/review-diff", json={"conversation_id": chat["id"], "target": "branch",
                                                     "ref": "missing"}).status_code == 404
    assert api.post("/api/editor/review-diff", json={"conversation_id": chat["id"], "target": "branch",
                                                     "ref": "-x"}).status_code == 400
    assert api.post("/api/editor/review-diff", json={"conversation_id": chat["id"],
                                                     "reviewers": ["bogus"]}).status_code == 400
    assert api.post("/api/editor/review-diff", json={"conversation_id": "nope", "target": "branch",
                                                     "ref": "same"}).status_code == 404

    lan = TestClient(api.app, client=LAN)
    token = lan.post("/api/auth/register", json={"username": "rete", "password": "segreta123-test-passphrase"}).json()["token"]
    response = lan.post("/api/editor/review-diff", json={"path": str(root), "target": "branch", "ref": "same"},
                        headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 403
