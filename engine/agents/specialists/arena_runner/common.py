"""The Arena's limits and prompts."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    pass


logger = logging.getLogger("engine.agents.specialists.arena_runner")

MIN_ATTEMPTS, MAX_ATTEMPTS, DEFAULT_ATTEMPTS = 2, 4, 3
APPROACH_HINTS = (
    "make the smallest, most direct change that solves the task.",
    "first think about the edge cases and how to test them, then implement a complete solution.",
    "consider a design different from the most obvious one; favour robustness and clear code.",
    "keep the code simple and readable; refactor the touched code if it makes the solution cleaner.",
)
ATTEMPT_TEMPERATURES = (0.5, 0.8, 0.95, 0.65)
# Tools a worktree agent must not have: they act outside the copy (persistent terminals and kernels of the
# chat, restore points, other agents, git history) or would nest another best-of-N
ISOLATED_EXCLUDED_TOOLS = frozenset({
    "shell_session", "python_session", "reset_python_session", "undo_changes", "try_candidates", "git_commit",
    "git_branch", "git_clone", "install_package", "delegate_task", "delegate_parallel", "arena", "open_project",
    "close_project", "open_path", "save_skill", "git_start_branch", "git_commit_changes", "git_push", "forge_pr",
    "changelog_entry", "julia_session", "julia_perf", "julia_pkg", "enter_worktree", "exit_worktree",
})
ISOLATION_NOTE = """

## Isolated working copy
You are working in an ISOLATED COPY of the project: {path}
Relative paths, searches and tests start there. Change only files inside this folder: the real project is not
touched, the user will review your changes as a diff and decide whether to apply them. Do not commit.
When you are done run the tests if the project has any, then reply with a short report of what you changed.{hint}"""
JUDGE_PROMPT = """You review a code change made to solve a task. Be strict and brief.

TASK:
{task}

TEST RESULT: {tests}

DIFF:
```diff
{diff}
```

Answer with exactly two lines:
RATING: <integer 1-10: how well the change solves the task, correctly and without breaking other code>
SUMMARY: <one or two sentences: what the change does and its main weakness>"""
MAX_JUDGE_DIFF_CHARS = 7000
TEST_TIMEOUT_S = 900
PAIRWISE_PROMPT = """Two code changes were made to solve the same task. Decide which one solves it better: correct,
complete, without breaking other code, and no larger than needed. Be strict and brief.

TASK:
{task}

CHANGE A ({facts_a}):
```diff
{diff_a}
```

CHANGE B ({facts_b}):
```diff
{diff_b}
```

Answer with exactly two lines:
WINNER: A or B
REASON: <one sentence>"""
PAIRWISE_MARGIN = 25.0              # the pairwise judge runs only when the two best scores are this close
CROSS_SLOT_OFFSET = 100             # worktree numbers of the cross-test copies (attempt n -> 100 + n)
MAX_CROSS_TEST_FILES = 6            # test files of the other attempts run on one attempt at most
