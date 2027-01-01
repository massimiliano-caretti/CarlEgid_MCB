"""
Git history facts of the index (bounded): files changed together (co-change pairs) and per-file churn / last authors.

One `git log --name-only` over the last N non-merge commits (default 300, timeout 20 s). Commits touching many files
(mass renames, formatting, vendoring) are skipped for the pairs: they relate everything to everything.
"""

from __future__ import annotations

import itertools
import os
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

GIT_TIMEOUT_S = 20
MAX_FILES_PER_COMMIT = 40          # bigger commits do not count for co-change
MAX_AUTHORS = 3


@dataclass
class GitFacts:
    head: str = ""
    commits: int = 0
    pairs: Counter = field(default_factory=Counter)                 # (path_a, path_b) with a < b -> commits together
    churn: dict[str, int] = field(default_factory=dict)             # path -> commits touching it
    authors: dict[str, list[str]] = field(default_factory=dict)     # path -> most frequent recent authors
    last_change: dict[str, float] = field(default_factory=dict)     # path -> unix time of the last commit


def _git(root: Path, *args: str, timeout: float = GIT_TIMEOUT_S) -> str | None:
    from engine.sandbox.git_safety import git_argv   # the repository's own config never runs programs (gpg.program...)

    try:
        completed = subprocess.run(git_argv(root, "-c", "core.quotepath=off", *args, cwd_option=False), cwd=root,
                                   capture_output=True,
                                   timeout=timeout,
                                   env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout.decode("utf-8", errors="replace")


def head_of(root: Path) -> str:
    output = _git(root, "rev-parse", "HEAD")
    return output.strip() if output else ""


def collect(root: Path, max_commits: int = 300) -> GitFacts | None:
    """Co-change and churn of the last `max_commits` commits (paths relative to root); None outside git."""
    head = head_of(root)
    if not head:
        return None
    output = _git(root, "log", f"-n{max(1, int(max_commits))}", "--no-merges", "--name-only", "--relative",
                  "--format=%x1e%H%x1f%at%x1f%an")
    if output is None:
        return None
    facts = GitFacts(head=head)
    author_counts: dict[str, Counter] = defaultdict(Counter)
    for record in output.split("\x1e"):
        record = record.strip("\n")
        if not record:
            continue
        header, _, body = record.partition("\n")
        parts = header.split("\x1f")
        if len(parts) < 3:
            continue
        try:
            when = float(parts[1])
        except ValueError:
            when = 0.0
        author = parts[2]
        files = sorted({line.strip() for line in body.splitlines() if line.strip()})
        if not files:
            continue
        facts.commits += 1
        for path in files:
            facts.churn[path] = facts.churn.get(path, 0) + 1
            author_counts[path][author] += 1
            facts.last_change[path] = max(facts.last_change.get(path, 0.0), when)
        if len(files) <= MAX_FILES_PER_COMMIT:
            for a, b in itertools.combinations(files, 2):
                facts.pairs[(a, b)] += 1
    facts.authors = {path: [name for name, _ in counts.most_common(MAX_AUTHORS)] for path, counts in author_counts.items()}
    return facts
