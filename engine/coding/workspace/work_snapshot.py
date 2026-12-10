"""
The snapshot a verdict is about: the exact state of a git project's working tree, as one stable id.

  snapshot_of(root)   "commit:<sha>"  the working tree is exactly the commit HEAD (nothing uncommitted)
                      "tree:<sha>"    it has uncommitted changes: the git tree object of the whole working tree
                                      (tracked files with their changes and untracked, not ignored files), built in a
                                      temporary index, so the user's index and files are never touched
                      ""              not a git project (or git failed): no snapshot can be named

A tester's or reviewer's verdict (engine/agents/roles) is bound to the id it checked: the same id later means the same
files, a different one means the verdict is about another state. Read only: nothing is written to the repository but
the objects of that tree, which git's garbage collection removes when nothing refers to them.
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from engine.coding.workspace.command_snapshot import _git, _has_head, _worktree_tree, repo_of

logger = logging.getLogger(__name__)

COMMIT, TREE = "commit:", "tree:"


def snapshot_of(root: Path | str) -> str:
    """The snapshot id of the project's working tree now ("" when it cannot be named)."""
    repo = repo_of(Path(root))
    if repo is None:
        return ""
    top, pathspec = repo
    try:
        tree = _worktree_tree(top, pathspec)
        if _has_head(top):
            head = _git(top, "rev-parse", "HEAD", "HEAD^{tree}")
            lines = head.stdout.split()
            if head.returncode == 0 and len(lines) == 2 and lines[1] == tree:
                return COMMIT + lines[0]
        return TREE + tree
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        logger.info("No snapshot of %s: %s", root, exc)
        return ""


def same_snapshot(first: str, second: str) -> bool:
    """Two ids name the same state (a commit and the tree of that commit are not compared: ids must match)."""
    return bool(first) and str(first).strip() == str(second).strip()
