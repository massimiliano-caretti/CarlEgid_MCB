"""
FEAT-7: the automations kept in a Git repository (engine/assistant/scheduler/automation_git.py): off by default
(nothing written), on every change is one commit under the account's name, a renamed automation keeps its history,
an old version is read back for a restore, a deleted one is said so, a bad commit id is refused, and the owner's
global git configuration (hooks, aliases, signing) never steers the repository.
"""

from __future__ import annotations

import shutil
import time
from types import SimpleNamespace

import pytest

from engine.assistant.scheduler import automation_git

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _settings(tmp_path, **options):
    return SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path / "data"),
                           integrations={"automation_git": {"enabled": True, **options}})


TASK = {"id": "0123456789abcdef", "title": "Morning news", "kind": "agent_task", "schedule_type": "daily",
        "schedule": {"time": "07:30", "allowed_tools": ["web_search"]}, "enabled": True, "parameters": [],
        "delivery": "push", "allowed_tools": ["web_search"], "next_run_at": "2026-11-30T06:30:00+00:00",
        "last_status": "ok", "state": {"seen": 3}}


def test_off_by_default_nothing_is_written(tmp_path):
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path), integrations={})
    assert not automation_git.enabled(settings)
    assert automation_git.record_quietly(settings, TASK, "Goal: news", "max", "create") == ""
    assert not any(tmp_path.iterdir()) and automation_git.history(settings, TASK["id"]) == []


def test_every_change_is_a_commit_and_a_version_comes_back(tmp_path, monkeypatch):
    hook_marker = tmp_path / "hook-ran"
    global_config = tmp_path / "gitconfig"
    global_config.write_text(f"[core]\n\thooksPath = {tmp_path}/hooks\n[commit]\n\tgpgsign = true\n")
    (tmp_path / "hooks").mkdir()
    (tmp_path / "hooks" / "pre-commit").write_text(f"#!/bin/sh\ntouch {hook_marker}\nexit 1\n")
    (tmp_path / "hooks" / "pre-commit").chmod(0o755)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))           # the owner's own configuration: ignored
    settings = _settings(tmp_path)

    started = time.perf_counter()
    first = automation_git.record(settings, TASK, "Goal: the news\n1. search", "max", "create")
    elapsed = time.perf_counter() - started
    assert len(first) == 40 and not hook_marker.exists() and elapsed < 2, elapsed
    path = automation_git.file_of(automation_git.repo_dir(settings), TASK["id"])
    text = path.read_text()
    assert path.name == "morning-news-01234567.yaml" and "next_run_at" not in text and "seen" not in text
    assert "allowed_tools" in text and text.count("web_search") == 1     # not repeated inside the schedule
    assert automation_git.record(settings, TASK, "Goal: the news\n1. search", "max", "create") == ""   # unchanged

    renamed = {**TASK, "title": "Evening news", "schedule": {"time": "19:00"}}
    second = automation_git.record(settings, renamed, "Goal: the evening news", "anna", "edit")
    path = automation_git.file_of(automation_git.repo_dir(settings), TASK["id"])
    assert path.name == "evening-news-01234567.yaml"
    rows = automation_git.history(settings, TASK["id"])
    assert [(row["sha"], row["author"], row["message"]) for row in rows] == [
        (second, "anna", "edit: Evening news"), (first, "max", "create: Morning news")]
    old = automation_git.version(settings, TASK["id"], first[:10])
    assert old["title"] == "Morning news" and old["skill_text"].startswith("Goal: the news")
    assert automation_git.edit_data(old)["schedule"] == {"time": "07:30"}

    gone = automation_git.record(settings, renamed, "", "max", "delete")
    assert automation_git.file_of(automation_git.repo_dir(settings), TASK["id"]) is None
    assert automation_git.history(settings, TASK["id"])[0]["sha"] == gone
    with pytest.raises(automation_git.GitProblem, match="deleted"):
        automation_git.version(settings, TASK["id"], gone)
    for bad in ("HEAD", "--all", "zz", "0" * 40):
        with pytest.raises(automation_git.GitProblem):
            automation_git.version(settings, TASK["id"], bad)


def test_push_needs_a_remote(tmp_path):
    with pytest.raises(automation_git.GitProblem, match="no remote"):
        automation_git.push(_settings(tmp_path))
    remote = tmp_path / "remote.git"
    automation_git.git(tmp_path, "init", "-q", "--bare", str(remote))
    settings = _settings(tmp_path, remote=str(remote))
    automation_git.record(settings, TASK, "Goal", "max", "create")
    automation_git.push(settings)
    assert automation_git.git(remote, "log", "--format=%s", "main").splitlines()[0] == "create: Morning news"
