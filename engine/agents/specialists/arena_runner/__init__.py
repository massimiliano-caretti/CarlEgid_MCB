"""
Arena: the same coding task attempted N times, each attempt in its own isolated copy of the project.

Inspired by "best of N" (see tools/candidate_tools.py, which does it on ONE file), but here every
attempt is a full coder agent with its tools, working in a worktree (coding/worktrees.py):
  1. the attempts run ONE AFTER THE OTHER (there is only one GPU: every model request already goes
     through the shared access of the GPU coordinator, and parallel agents would only slow each other
     down), each with a step and time budget, a different sampling and a different approach hint
  2. every attempt is scored in its worktree: tests (given command or detected), lint of the
     changed files, size of the diff, and a short judgement of the model
  3. the worktrees are removed; the record (coding/arena.py) keeps the ranked attempts with their
     diffs, and the user applies one (with a restore point) or discards them all from the Arena card
  4. hybrid verifier (verify_and_pick): the tests written by each attempt are run on the OTHER attempts (cross tests,
     each attempt in a fresh copy), an optional local critic model (agent.arena_critic_model, used only when
     installed) rates every attempt, a pairwise judge compares the two best (both orders: position bias), and the
     record gets the automatic pick (auto_pick, pick_reason). The user can still apply another attempt.

The same machinery runs a single specialist in isolation (delegate_task with isolated=true).
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, worktrees, scoring, running. Every name of the old module stays importable
# from here: its imports, then its definitions (re-exports).
import asyncio
import contextlib
import logging
import os
import re
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.agents.runs import agent_runs
from engine.coding.strategies.arena import (
    STATUS_FAILED, STATUS_READY, ArenaRecord, AttemptResult, arena_store, attempt_rank_key, score_attempt,
)
from engine.coding.analysis.diagnostics import diagnose_file
from engine.coding.workspace.worktrees import FileChange, Worktree, WorktreeManager, text_hash
from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext

if TYPE_CHECKING:
    from engine.app.container import EngineServices

from engine.agents.specialists.arena_runner.common import (
    APPROACH_HINTS,
    ATTEMPT_TEMPERATURES,
    CROSS_SLOT_OFFSET,
    DEFAULT_ATTEMPTS,
    ISOLATED_EXCLUDED_TOOLS,
    ISOLATION_NOTE,
    JUDGE_PROMPT,
    MAX_ATTEMPTS,
    MAX_CROSS_TEST_FILES,
    MAX_JUDGE_DIFF_CHARS,
    MIN_ATTEMPTS,
    PAIRWISE_MARGIN,
    PAIRWISE_PROMPT,
    TEST_TIMEOUT_S,
    logger,
)
from engine.agents.specialists.arena_runner.worktrees import (
    IsolatedServices,
    _work_context,
    drop_bytecode,
    isolated_task,
    rebase_changes,
    worktree_manager,
    write_changes,
)
from engine.agents.specialists.arena_runner.scoring import (
    _facts,
    critic_model,
    critic_rate,
    cross_validate,
    generated_tests,
    judge_attempt,
    lint_changes,
    pairwise_judge,
    parse_test_counts,
    parse_test_outcome,
    pick_reason,
    score_reproduction,
    score_worktree,
)
from engine.agents.specialists.arena_runner.running import (
    arena_summary,
    clamp_attempts,
    describe_attempt,
    run_isolated_delegation,
)


# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "run_arena": "running",
    "run_attempt": "running",
    "run_worktree_tests": "scoring",
    "verify_and_pick": "running",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{__name__}.{_PATCHED[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))
