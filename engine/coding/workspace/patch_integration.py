"""
Combining the patches of several workers in one git working tree: deterministic, never a model's judgement.

The patch integrator role (engine/agents/roles) calls it; the model only explains the report and asks the user the
questions it lists. In order:

  1. assess    every worker has assigned files, the assigned sets do not overlap, every patch is readable and changes
               something, and every file a patch touches is inside its worker's set (file_ownership.py, the same rules
               as the coding team). A file outside its set, or touched by two workers, is REFUSED; a missing set,
               an overlap, an empty patch, a folder with uncommitted changes or no git repository is a QUESTION for
               the user (status "ask_user"): nothing is applied in either case;
  2. apply     the patches in the given order: `git apply --check` then `git apply` each (git decides, never a model);
               the first that does not apply is a CONFLICT: every patch already applied is rolled back;
  3. checks    the caller's checks run on the combined tree (the role's runner gives the project's tests through the
               sandbox, run_worktree_tests); a failing check rolls everything back unless keep_on_failure;
  4. rollback  `git apply -R` of the applied patches in reverse order; when the tree is still not the starting one,
               each touched file is restored from HEAD (or removed when HEAD does not have it). The starting tree is
               clean (step 1), so nothing of the user's is lost.

The report names the snapshot before and the snapshot the checks ran on (work_snapshot.py), the git commands run
(the evidence) and, per worker, what happened. No commit is made: the combined change stays in the working tree.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from engine.coding.workspace.file_ownership import declared_overlaps, normal, ownership_conflicts
from engine.coding.workspace.work_snapshot import COMMIT, snapshot_of
from engine.core.atomic_write import remove_file

logger = logging.getLogger(__name__)

GIT_TIMEOUT_S = 60
OUTPUT_CHARS = 1500
INTEGRATED, REFUSED, CONFLICT = "integrated", "refused", "conflict"
CHECKS_FAILED, ASK_USER = "checks_failed", "ask_user"
STATUSES = (INTEGRATED, REFUSED, CONFLICT, CHECKS_FAILED, ASK_USER)
_DIFF_HEADER = re.compile(r"^diff --git a/(.+?) b/(.+)$", re.M)
_PLUS_MINUS = re.compile(r"^(?:\+\+\+|---) (?:[ab]/)?(.+?)\s*$", re.M)


@dataclass
class WorkerPatch:
    name: str
    files: list[str] = field(default_factory=list)       # assigned: paths, folders ("src/api/") or globs
    diff: str = ""                                      # a unified diff as `git diff` writes it


@dataclass
class CheckRun:
    command: str
    ok: bool
    output: str = ""


@dataclass
class IntegrationReport:
    status: str
    snapshot_before: str = ""
    snapshot_after: str = ""                 # the tree the checks ran on ("" = nothing was applied)
    applied: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    outside: list[str] = field(default_factory=list)
    overlapping: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    checks: list[CheckRun] = field(default_factory=list)
    rolled_back: bool = False
    commands: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == INTEGRATED

    def to_dict(self) -> dict:
        return asdict(self)

    def text(self) -> str:
        """The report for the model and the user (stable order, only facts)."""
        lines = [f"Integration: {self.status}", f"Snapshot before: {self.snapshot_before or 'unknown'}"]
        if self.snapshot_after:
            lines.append(f"Snapshot checked: {self.snapshot_after}")
        if self.applied:
            lines.append("Applied: " + ", ".join(self.applied))
        if self.changed:
            lines.append("Changed files: " + ", ".join(self.changed[:40]))
        for title, items in (("Outside the assigned files", self.outside), ("Touched by two workers", self.overlapping),
                             ("Conflicts", self.conflicts), ("Questions for the user", self.questions)):
            if items:
                lines.append(f"{title}:")
                lines += [f"- {item}" for item in items]
        for check in self.checks:
            lines.append(f"Check {'passed' if check.ok else 'FAILED'}: {check.command}"
                         + (f"\n{check.output[-OUTPUT_CHARS:]}" if check.output and not check.ok else ""))
        if self.rolled_back:
            lines.append("Rolled back: the working tree is again the snapshot before.")
        if self.commands:
            lines.append("Commands run: " + "; ".join(self.commands[:20]))
        return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Reading patches and assessing them (no git)
# --------------------------------------------------------------------------- #

def patch_paths(diff: str) -> list[str]:
    """The files a unified diff touches (both sides of a rename), in order, without /dev/null."""
    found: list[str] = []
    for old, new in _DIFF_HEADER.findall(diff or ""):
        found += [old, new]
    if not found:
        found = _PLUS_MINUS.findall(diff or "")
    return list(dict.fromkeys(normal(path) for path in found if path and path != "/dev/null"))


def assess(patches: list[WorkerPatch]) -> IntegrationReport:
    """Step 1 without git: refusals and questions ("integrated" here = nothing stops the apply)."""
    report = IntegrationReport(INTEGRATED)
    names = [patch.name for patch in patches]
    if not patches:
        report.questions.append("No worker patch was given: which patches should be combined?")
    if len(set(names)) != len(names):
        report.questions.append("Two workers have the same name: give each worker its own name.")
    for patch in patches:
        if not patch.files:
            report.questions.append(f"Worker {patch.name} has no assigned files: which files may its patch change?")
        if not patch.diff.strip():
            report.questions.append(f"Worker {patch.name} produced no change: combine the others without it?")
        elif not patch_paths(patch.diff):
            report.questions.append(f"The patch of worker {patch.name} is not a readable unified diff.")
    owned = [patch for patch in patches if patch.files]
    for overlap in declared_overlaps(owned):
        report.questions.append(f"The assigned files overlap ({overlap}): which worker owns them?")
    outside, overlapping = ownership_conflicts({p.name: patch_paths(p.diff) for p in owned}, owned)
    report.outside, report.overlapping = outside, overlapping
    report.changed = list(dict.fromkeys(path for patch in patches for path in patch_paths(patch.diff)))
    if outside or overlapping:
        report.status = REFUSED
    elif report.questions:
        report.status = ASK_USER
    return report


# --------------------------------------------------------------------------- #
# git
# --------------------------------------------------------------------------- #

def _git(root: Path, *args: str, stdin: str | None = None, index_file: str = "") -> subprocess.CompletedProcess:
    from engine.sandbox.git_safety import git_argv

    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    if index_file:
        env["GIT_INDEX_FILE"] = index_file
    # The repository's own config never runs programs (hooks, filters, fsmonitor): git_safety's overrides
    return subprocess.run(git_argv(root, *args, cwd_option=False), cwd=str(root), input=stdin, capture_output=True,
                          text=True, timeout=GIT_TIMEOUT_S, env=env)


def _apply(root: Path, patch: WorkerPatch, report: IntegrationReport, *extra: str,
           index_file: str = "") -> subprocess.CompletedProcess:
    args = ("apply", "--whitespace=nowarn", *extra, "-")
    report.commands.append(f"git {' '.join(args[:-1])} <patch of {patch.name}>")
    return _git(root, *args, stdin=patch.diff if patch.diff.endswith("\n") else patch.diff + "\n",
                index_file=index_file)


def _in_head(root: Path, path: str) -> bool:
    return _git(root, "cat-file", "-e", f"HEAD:{path}").returncode == 0


def rollback(root: Path, applied: list[WorkerPatch], before: str, report: IntegrationReport) -> bool:
    """The working tree back to `before` (reverse patches, then file by file from HEAD); True when it is."""
    for patch in reversed(applied):
        _apply(root, patch, report, "-R")
    if snapshot_of(root) == before:
        return True
    for path in report.changed:
        if _in_head(root, path):
            report.commands.append(f"git checkout HEAD -- {path}")
            _git(root, "checkout", "HEAD", "--", path)
        else:
            target = (root / path).resolve()
            if target.is_relative_to(root.resolve()) and target.is_file():
                report.commands.append(f"remove {path}")
                remove_file(target)
    restored = snapshot_of(root) == before
    if not restored:
        logger.warning("Integration rollback in %s did not restore %s", root, before)
    return restored


Checks = Callable[[Path], list[CheckRun]]


def integrate(root: Path | str, patches: list[WorkerPatch], checks: Checks | None = None,
              keep_on_failure: bool = False) -> IntegrationReport:
    """Steps 1-4 of the module docstring in the git working tree `root`; the report says what happened."""
    root = Path(root)
    report = assess(patches)
    before = snapshot_of(root)
    report.snapshot_before = before
    if report.status != INTEGRATED:
        return report
    if not before:
        report.status = ASK_USER
        report.questions.append(f"{root} is not a git repository: integrate in a git worktree of the project?")
        return report
    if not before.startswith(COMMIT):
        report.status = ASK_USER
        report.questions.append("The folder has uncommitted changes: commit or set them aside first, or integrate in "
                                "a clean worktree?")
        return report
    applied: list[WorkerPatch] = []
    for patch in patches:
        checked = _apply(root, patch, report, "--check")
        if checked.returncode != 0:
            report.conflicts.append(f"{patch.name}: {(checked.stderr or checked.stdout).strip()[:400]}")
            break
        done = _apply(root, patch, report)
        if done.returncode != 0:                      # applied with --check yet failed: treated as a conflict
            report.conflicts.append(f"{patch.name}: {(done.stderr or done.stdout).strip()[:400]}")
            break
        applied.append(patch)
    if report.conflicts:
        report.status = CONFLICT
        report.rolled_back = rollback(root, applied, before, report)
        return report
    report.applied = [patch.name for patch in applied]
    report.snapshot_after = snapshot_of(root)
    report.checks = list(checks(root)) if checks is not None else []
    if any(not check.ok for check in report.checks):
        report.status = CHECKS_FAILED
        if not keep_on_failure:
            report.rolled_back = rollback(root, applied, before, report)
    return report


def dry_run(root: Path | str, patches: list[WorkerPatch]) -> IntegrationReport:
    """
    Steps 1-2 in a TEMPORARY index holding the working tree as it is (`git apply --cached`): ownership, order and
    conflicts decided by code without writing a file of the project. "integrated" here means the patches combine
    onto snapshot_before; snapshot_after is the combined tree ("tree:<sha>"). Uncommitted changes are fine: nothing
    is written, so nothing needs a rollback.
    """
    root = Path(root)
    report = assess(patches)
    report.snapshot_before = snapshot_of(root)
    if report.status != INTEGRATED:
        return report
    if not report.snapshot_before:
        report.status = ASK_USER
        report.questions.append(f"{root} is not a git repository: the patches cannot be checked by git.")
        return report
    tree = report.snapshot_before.split(":", 1)[1]
    if report.snapshot_before.startswith(COMMIT):
        tree = _git(root, "rev-parse", f"{tree}^{{tree}}").stdout.strip()
    handle, index_file = tempfile.mkstemp(prefix="carlegid-integration-")
    os.close(handle)
    os.unlink(index_file)
    try:
        _git(root, "read-tree", tree, index_file=index_file)
        for patch in patches:
            done = _apply(root, patch, report, "--cached", index_file=index_file)
            if done.returncode != 0:
                report.conflicts.append(f"{patch.name}: {(done.stderr or done.stdout).strip()[:400]}")
                report.status = CONFLICT
                return report
            report.applied.append(patch.name)
        report.snapshot_after = "tree:" + _git(root, "write-tree", index_file=index_file).stdout.strip()
    finally:
        Path(index_file).unlink(missing_ok=True)
    return report


def worker_patches(raw) -> list[WorkerPatch]:
    """[{"name", "files", "diff"}] (a TaskBrief's inputs["patches"]) as WorkerPatch; bad entries are skipped."""
    found = []
    for index, item in enumerate(raw or [], 1):
        if not isinstance(item, dict):
            continue
        files = item.get("files") or []
        files = [files] if isinstance(files, str) else [str(f) for f in files if str(f).strip()]
        found.append(WorkerPatch(str(item.get("name") or f"worker{index}"), files, str(item.get("diff") or "")))
    return found
