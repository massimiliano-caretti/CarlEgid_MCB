"""
PC-3.2 (GPU trial 2026-12-19, "parallel headless sessions", 0/2 items done): both `carlegid batch` items failed at
their commit with "Author identity unknown". The machine has no global git identity and the scratch repository was
made with `git -c user.name=... -c user.email=... commit` (identity for that one command only), so the item's own
commit on its carlegid/batch- branch had none. Offline, on a real git repository with an empty global config:

  - the item's commit succeeds with CarlEgid's identity when git has none (no user.name / user.email anywhere);
  - the person's identity is kept whenever git has one (the repository's or the global config);
  - git_safety.identity_args: the `-c` fallback only when `git var` cannot tell who commits.
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess

import pytest

from engine.coding.workspace import chat_worktree
from engine.integrations.forge import batch_items
from engine.sandbox import git_safety

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
BRANCH = "carlegid/batch-20261219-1-fix-the-sum"
ONE_COMMAND = ["-c", "user.name=CarlEgid trial", "-c", "user.email=trial@localhost"]   # scripts/trials/trial_common.py


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture()
def no_identity(tmp_path, monkeypatch):
    """A machine where git knows nobody: empty global config, no system config, no identity variables."""
    empty = tmp_path / "gitconfig"
    empty.write_text("")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("EMAIL", "")
    for name in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(name, raising=False)
    return empty


def make_repo(tmp_path, identity: bool):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    if identity:
        git(repo, "config", "user.name", "Owner")
        git(repo, "config", "user.email", "owner@example.org")
    (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    git(repo, "add", ".")
    git(repo, *([] if identity else ONE_COMMAND), "commit", "-q", "-m", "start")
    return repo


def item_commit(services, repo):
    conversation = services.conversations.create_conversation()
    services.conversations.update_conversation(conversation["id"], code_folder=str(repo))
    conversation = services.conversations.get_conversation(conversation["id"])
    worktree = asyncio.run(chat_worktree.start(services, conversation, branch=BRANCH, from_head=True))
    (worktree.path / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    return worktree, asyncio.run(batch_items.commit(services, conversation["id"], worktree, "Fix the sum"))


def test_an_item_commits_on_a_machine_where_git_knows_nobody(services, tmp_path, no_identity):
    repo = make_repo(tmp_path, identity=False)
    worktree, summary = item_commit(services, repo)
    assert summary["commit"] and summary["commits"] == 1, summary
    assert git(worktree.path, "log", "-1", "--format=%an <%ae>|%cn <%ce>").strip() == \
        "CarlEgid <carlegid@localhost>|CarlEgid <carlegid@localhost>"


def test_the_persons_identity_is_kept_when_git_has_one(services, tmp_path, no_identity):
    repo = make_repo(tmp_path, identity=True)
    worktree, summary = item_commit(services, repo)
    assert summary["commit"], summary
    assert git(worktree.path, "log", "-1", "--format=%an <%ae>").strip() == "Owner <owner@example.org>"


def test_the_fallback_is_given_only_when_git_cannot_tell_who_commits(tmp_path, no_identity):
    assert git_safety.identity_args(make_repo(tmp_path, identity=False)) == \
        ["-c", "user.name=CarlEgid", "-c", "user.email=carlegid@localhost"]
    no_identity.write_text("[user]\n\tname = Owner\n\temail = owner@example.org\n")
    assert git_safety.identity_args(tmp_path / "repo") == []
