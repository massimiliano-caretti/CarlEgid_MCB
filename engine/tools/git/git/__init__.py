"""
Git tools to work on the user's code projects.

Reading (automatic):   git_status, git_diff, git_log, git_commit_plan
Writing (permission):  git_commit, git_branch, git_clone, git_start_branch, git_commit_changes, changelog_entry
Outward (ALWAYS asks): git_push - also with full access or "always allow"; refused for network users and
                       for contexts nobody can approve from (bridges, API), unless the owner pre-approved the
                       tool for an automation (engine/integrations/forge, engine/tools/git/forge.py)

Commands are run without a shell (separate arguments): a commit message
or a branch name cannot inject commands. Commits never include secrets (the security gate's secret scan of the
lines they add), ignored files or files outside the repository / the open project; stray untracked files (logs,
caches, backups) are proposed in no plan and left out of add_all; integrations.forge.verified_commits (off by
default) warns about or refuses files changed after the last passing tests (engine/integrations/forge/verified.py).
A project whose writes a folder rule denies never pushes nor touches its pull requests (Impact.rule_writes).
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, changelog_entry, git_branch, git_clone, git_commit, git_commit_changes,
# git_commit_plan, git_diff, git_log, git_push, git_start_branch, git_status. Every name of the old module stays
# importable from here: its imports, then its definitions (re-exports).
import asyncio
import os
import re
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult, resolve_target, truncate
from engine.tools.code.execution import run_process
from engine.tools.git import git_schemas as schemas
from engine.sandbox.git_safety import git_argv_async

del run_process
from engine.tools.git.git.common import (
    FORGE_DEFAULTS,
    GIT_TIMEOUT_S,
    as_result,
    branch_template,
    forge_config,
    git,
    git_card,
    outside_project,
    repo_for,
    repository,
    staged_secret_refusal,
)
from engine.tools.git.git.changelog_entry import (
    ChangelogEntryTool,
)
from engine.tools.git.git.git_branch import (
    BRANCH_PATTERN,
    GitBranchTool,
)
from engine.tools.git.git.git_clone import (
    GitCloneTool,
)
from engine.tools.git.git.git_commit import (
    GitCommitTool,
)
from engine.tools.git.git.git_commit_changes import (
    GitCommitChangesTool,
    MAX_COMMITS,
)
from engine.tools.git.git.git_commit_plan import (
    GitCommitPlanTool,
)
from engine.tools.git.git.git_diff import (
    GitDiffTool,
)
from engine.tools.git.git.git_log import (
    GitLogTool,
)
from engine.tools.git.git.git_push import (
    GitPushTool,
    PUSH_TIMEOUT_S,
    branch_secret_hits,
)
from engine.tools.git.git.git_start_branch import (
    GitStartBranchTool,
    related_files,
)
from engine.tools.git.git.git_status import (
    GitStatusTool,
)


# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "run_process": "common",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{__name__}.{_PATCHED[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))
