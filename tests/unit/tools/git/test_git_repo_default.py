"""The git tools default `repo` to the open project, so strict validation must not refuse a call without it."""

import pytest

from engine.tools.framework.arguments import tool_argument_check
from engine.tools.git.git import GitBranchTool, GitCommitTool, GitDiffTool, GitLogTool, GitStatusTool


@pytest.mark.parametrize("tool, arguments", [(GitStatusTool(), {}), (GitDiffTool(), {}), (GitLogTool(), {}),
                                             (GitCommitTool(), {"message": "x"}), (GitBranchTool(), {"name": "b"})])
def test_repo_is_optional(tool, arguments):
    assert not tool_argument_check(tool, arguments, strict=True).violations


def test_commit_still_needs_a_message():
    assert tool_argument_check(GitCommitTool(), {}, strict=True).violations
