"""The git and forge tools' schemas are their real contract: what run() defaults is optional, what it needs is required."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from engine.tools.framework.arguments import tool_argument_check
from engine.tools.git import forge, git as git_tools

REPO_DEFAULTING = [git_tools.GitStatusTool, git_tools.GitDiffTool, git_tools.GitLogTool, git_tools.GitCommitTool,
                   git_tools.GitBranchTool, git_tools.GitStartBranchTool, git_tools.GitCommitPlanTool,
                   git_tools.GitCommitChangesTool, git_tools.GitPushTool, git_tools.ChangelogEntryTool,
                   forge.ForgeIssueTool, forge.ForgePrTool, forge.ForgeCiTool, forge.ForgeReviewTool]


def violations(tool, arguments: dict) -> list[str]:
    return tool_argument_check(tool, arguments, True).violations


@pytest.mark.parametrize("tool_class", [git_tools.GitStatusTool, git_tools.GitLogTool, git_tools.GitDiffTool])
def test_reading_tools_accept_an_empty_call(tool_class):
    # Real recorded calls: git_status / git_log / git_diff with {} ran on the open project and succeeded
    assert violations(tool_class(), {}) == []


@pytest.mark.parametrize("tool_class", REPO_DEFAULTING)
def test_repo_is_optional_and_defaults_to_the_open_project(tool_class):
    schema = tool_class().definition().input_schema
    assert "repo" not in schema.get("required", [])
    assert schema["properties"]["repo"]["default"] == "."


def test_recorded_and_typical_calls_pass():
    assert violations(git_tools.GitDiffTool(), {"repo": ".", "staged": True, "path": "src/a.py"}) == []
    assert violations(git_tools.GitLogTool(), {"count": "20"}) == []                 # "20" -> 20
    assert violations(git_tools.GitCommitTool(), {"message": "fix: x", "add_all": True}) == []
    assert violations(git_tools.GitBranchTool(), {"name": "feat/x", "create": True}) == []
    assert violations(git_tools.ChangelogEntryTool(), {"entry": "Faster start"}) == []    # section: Changed
    assert violations(git_tools.GitStartBranchTool(), {"title": "Handle empty input", "issue": "12"}) == []


def test_what_run_needs_stays_required():
    assert violations(git_tools.GitCommitTool(), {}) != []                         # message
    assert violations(git_tools.GitBranchTool(), {}) != []                         # name
    assert violations(git_tools.GitCloneTool(), {}) != []                          # url
    assert violations(git_tools.GitCommitChangesTool(), {}) != []                  # commits
    assert violations(forge.ForgeIssueTool(), {}) != []                            # number


def test_forge_pr_catalogue_requires_each_actions_arguments():
    tool = forge.ForgePrTool()
    assert violations(tool, {"action": "create"}) == []
    assert violations(tool, {"action": "merge"}) == []
    assert violations(tool, {"action": "edit", "title": "New title"}) == []
    assert violations(tool, {"action": "reply", "thread_id": "T1", "body": "done"}) == []
    assert any("body" in v for v in violations(tool, {"action": "comment"}))
    assert any("thread_id" in v for v in violations(tool, {"action": "resolve"}))
    assert violations(tool, {}) != []                                                # action


def test_network_hints():
    local = [git_tools.GitStatusTool, git_tools.GitDiffTool, git_tools.GitLogTool, git_tools.GitCommitTool,
             git_tools.GitCommitPlanTool, git_tools.ChangelogEntryTool]
    for tool_class in local:
        assert tool_class().definition().annotations.open_world_hint is False, tool_class.name
    for tool_class in (git_tools.GitCloneTool, git_tools.GitPushTool, forge.ForgePrTool, forge.ForgeIssueTool):
        assert tool_class().definition().annotations.open_world_hint is True, tool_class.name


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_git_status_without_repo_runs_on_the_open_project(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "new.txt").write_text("x", encoding="utf-8")
    context = SimpleNamespace(code_root=tmp_path, services=SimpleNamespace(
        settings=SimpleNamespace(agent=SimpleNamespace(max_tool_output_chars=4000))))
    result = asyncio.run(git_tools.GitStatusTool().run({}, context))
    assert result.ok and "new.txt" in result.output
