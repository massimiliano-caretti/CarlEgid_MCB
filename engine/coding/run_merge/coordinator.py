"""
The merge coordinator: N finished isolated runs brought into one project, ONE AT A TIME, in plan order (runs.py).

For each run, every file it changed, against what the project holds now:
  1. the project still has the content the run started from      -> the run's content, as is
  2. the project already has the run's content                   -> nothing to do
  3. both changed it                                             -> a 3-way merge (text_merge.py: git's in a git
     repository, Python's otherwise) on the base the run started from: the run's recorded `before` when its hash is
     the start hash, else the project's content before this merge began, else a version in the git history with that
     hash; no base found is a conflict left for the user
  4. the 3-way merge conflicts
       a generated file (generated.py: the project's rules, then the built-in ones) -> its data rule: union of keys /
         lines, or the project's declared command rebuilds it after the run's other files are written
       any other file -> the model resolves it with both sides and the base shown and the order to keep both intents
         (resolver.py); the result must parse
     a conflict nothing resolves leaves the WHOLE run for the user (none of its files is written): never one side
     taken in place of the other.
Then the run's files are written (each one's original first given to `before_write`: the restore point), rebuilt
when a rule says so, and the tests covering the touched files run (`tests`). Failing tests roll the run back; the same
tests are then run on the project without it: when they failed there too (the same names), the run is written again
with a note, otherwise it stays left for the user with the failures.

Everything the coordinator needs from outside comes in MergeHooks (model, tests, rebuild, restore point, status), so
it runs the same in a chat turn, behind a card's button or in a test with scripted hooks.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

from engine.coding.run_merge import generated as rules
from engine.coding.run_merge.report import (AS_IS, GIT_MERGE, LEFT, MERGED, MODEL, REBUILT, RESOLVED, RESOLVED_HOW,
                                            TEXT_MERGE, UNION_KEYS, UNION_LINES, FileMerge, MergeReport, RunOutcome)
from engine.coding.run_merge.resolver import Ask, resolve, syntax_problem
from engine.coding.run_merge.runs import MergeRun, plan_order
from engine.coding.run_merge.text_merge import GIT, TEXT, TextMerge, merge_text
from engine.coding.workspace.worktrees import FileChange, is_git_repository
from engine.core.atomic_write import atomic_write, replace_problem
from engine.core.i18n import msg

logger = logging.getLogger(__name__)

GIT_HISTORY_DEPTH = 30               # versions of a file searched for a run's base
PASSED, FAILED, NONE = "passed", "failed", "none"


@dataclass
class RelatedTests:
    status: str = NONE               # passed | failed | none (no test covers the touched files)
    detail: str = ""                 # e.g. "3 passed in tests/test_api.py"
    failing: list[str] = field(default_factory=list)


Tests = Callable[[Path, list[str]], Awaitable[RelatedTests]]
Rebuild = Callable[[Path, str, str], Awaitable[str]]          # (root, path, command) -> "" or the failure


@dataclass
class MergeHooks:
    ask: Ask | None = None                                    # the model, for code conflicts
    tests: Tests | None = None                                # the tests covering the touched files
    rebuild: Rebuild | None = None                            # a generated file's declared command
    before_write: Callable[[Path, bytes | None], None] | None = None   # the restore point (once per file)
    status: Callable[[str], Awaitable[None]] | None = None


class LeftForUser(Exception):
    """A file of the run nothing could merge: the whole run is left (reason: a msg(); conflict: what clashed)."""

    def __init__(self, path: str, reason: str, conflict: str = ""):
        super().__init__(reason)
        self.path, self.reason, self.conflict = path, reason, conflict


@dataclass
class _Write:
    target: Path
    path: str
    text: str | None                 # None = delete the file
    how: str
    rebuild: str = ""                # a command that rebuilds the file after the run's files are written


# --------------------------------------------------------------------------- #
# Reading the project and finding a run's base
# --------------------------------------------------------------------------- #

def _sha(data: bytes | None) -> str:
    return hashlib.sha1(data).hexdigest() if data is not None else ""


def _read(target: Path) -> bytes | None:
    try:
        return target.read_bytes() if target.is_file() else None
    except OSError:
        return None


def _text(data: bytes | None) -> str | None:
    if data is None or b"\0" in data[:8192]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _history_version(root: Path, path: str, wanted: str) -> str | None:
    """A version of `path` in the git history whose bytes hash to `wanted` (the run's start)."""
    from engine.sandbox.git_safety import git_argv

    try:
        log = subprocess.run(git_argv(root, "log", f"-n{GIT_HISTORY_DEPTH}", "--format=%H", "--", path),
                             capture_output=True, timeout=30)
        for commit in log.stdout.decode().split():
            shown = subprocess.run(git_argv(root, "cat-file", "blob", f"{commit}:{path}"), capture_output=True,
                                   timeout=30)
            if shown.returncode == 0 and _sha(shown.stdout) == wanted:
                return _text(shown.stdout)
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def base_of(change: FileChange, original: bytes | None, root: Path, git: bool) -> str | None:
    """The content the run started from (module docstring step 3); None when it cannot be found."""
    if not change.before_hash:
        return ""                                           # the run added the file
    if change.before is not None and _sha(change.before.encode("utf-8")) == change.before_hash:
        return change.before
    if original is not None and _sha(original) == change.before_hash:
        return _text(original)
    return _history_version(root, change.path, change.before_hash) if git else None


# --------------------------------------------------------------------------- #
# One file
# --------------------------------------------------------------------------- #

def _conflict_excerpt(merged: TextMerge) -> str:
    return "\n".join("".join(["<<<<<<< project\n", *block.ours, "||||||| base\n", *block.base, "=======\n",
                              *block.theirs, ">>>>>>> run\n"]) for block in merged.blocks[:3])


class _RunMerger:
    def __init__(self, root: Path, hooks: MergeHooks, git: bool, merge_rules: rules.MergeRules,
                 originals: dict[str, bytes | None], intents: dict[str, list[str]]):
        self.root, self.hooks, self.git, self.rules = root, hooks, git, merge_rules
        self.originals = originals             # each file as it was before the whole merge began
        self.intents = intents                 # path -> the tasks of the runs already merged into it

    async def plan_file(self, run: MergeRun, change: FileChange) -> _Write | None:
        target = (self.root / change.path).resolve()
        if not target.is_relative_to(self.root):
            raise LeftForUser(change.path, msg("Path outside the project: {path}", path=change.path))
        current = await asyncio.to_thread(_read, target)
        self.originals.setdefault(change.path, current)
        if _sha(current) == change.before_hash:
            return _Write(target, change.path, change.after, AS_IS)
        ours = _text(current)
        if (change.after is None and current is None) or (ours is not None and ours == change.after):
            return None                                          # the project already holds the run's result
        if current is None or change.after is None:
            raise LeftForUser(change.path, msg("{path}: deleted on one side and changed on the other",
                                               path=change.path))
        if ours is None:
            raise LeftForUser(change.path, msg("{path}: not a text file", path=change.path))
        base = await asyncio.to_thread(base_of, change, self.originals.get(change.path), self.root, self.git)
        if base is None:
            raise LeftForUser(change.path, msg("{path}: changed by the run and in the project, and the version both "
                                               "started from is unknown", path=change.path))
        merged = await asyncio.to_thread(merge_text, base, ours, change.after, self.root if self.git else None)
        engine = GIT_MERGE if merged.engine == GIT else TEXT_MERGE
        if merged.clean:
            problem = await asyncio.to_thread(syntax_problem, change.path, ours, merged.text)
            if problem:
                raise LeftForUser(change.path, msg("{path}: the automatic merge does not parse: {problem}",
                                                   path=change.path, problem=problem.splitlines()[0]))
            return _Write(target, change.path, merged.text, engine)
        return await self._resolve(run, change, target, base, ours, merged)

    async def _resolve(self, run: MergeRun, change: FileChange, target: Path, base: str, ours: str,
                       merged: TextMerge) -> _Write:
        rule = self.rules.rule_for(change.path)
        excerpt = _conflict_excerpt(merged)
        if rule is not None and rule.how == rules.REGENERATE:
            if not rule.command:
                raise LeftForUser(change.path, msg("{path}: a generated file with no command to rebuild it (declare "
                                                   "one in CarlEgid.md, merge: regenerate:)", path=change.path), excerpt)
            return _Write(target, change.path, ours, REBUILT, rebuild=rule.command)
        if rule is not None:
            try:
                text = rules.union(rule.how, base, ours, change.after)
                return _Write(target, change.path, text, UNION_KEYS if rule.how == rules.JSON_UNION else UNION_LINES)
            except rules.UnionConflict as exc:
                if rule.declared:                              # the project said: data, never code
                    raise LeftForUser(change.path, msg("{path}: the data rule could not merge it: {problem}",
                                                       path=change.path, problem=str(exc)), excerpt) from exc
        earlier = "; ".join(self.intents.get(change.path, [])) or "the user's current version of the file"
        if self.hooks.status is not None:
            await self.hooks.status(msg("Resolving a conflict in {path}: both changes kept", path=change.path))
        resolution = await resolve(change.path, merged, ours, f"the result of: {earlier}", run.task, self.hooks.ask)
        if resolution.text is None:
            raise LeftForUser(change.path, resolution.reason, excerpt)
        return _Write(target, change.path, resolution.text, MODEL)


# --------------------------------------------------------------------------- #
# Writing a run and taking it back
# --------------------------------------------------------------------------- #

def _write_all(writes: list[_Write], before_write) -> dict[Path, bytes | None]:
    """Writes the run's files; returns what each held (for a rollback). Nothing is written when one cannot be."""
    for item in writes:
        if item.target.is_file() and replace_problem(item.target):
            raise LeftForUser(item.path, msg("A file cannot be replaced safely, nothing was applied: {problem}",
                                             problem=replace_problem(item.target)))
    previous: dict[Path, bytes | None] = {}
    try:
        for item in writes:
            previous[item.target] = _read(item.target)
            if before_write is not None:
                before_write(item.target, previous[item.target])
            if item.text is None:
                item.target.unlink(missing_ok=True)
            else:
                item.target.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(item.target, item.text)
    except OSError as exc:                                   # a half-written run is put back as it was
        _restore(previous)
        raise LeftForUser(item.path, msg("{path}: could not be written: {problem}", path=item.path,
                                         problem=str(exc))) from exc
    return previous


def _restore(previous: dict[Path, bytes | None]) -> None:
    for target, data in previous.items():
        if data is None:
            target.unlink(missing_ok=True)
        else:
            atomic_write(target, data)


async def _rebuild(root: Path, writes: list[_Write], hooks: MergeHooks) -> str:
    for item in writes:
        if not item.rebuild:
            continue
        if hooks.rebuild is None:
            return msg("{path}: a generated file with no command to rebuild it (declare one in CarlEgid.md, merge: "
                       "regenerate:)", path=item.path)
        problem = await hooks.rebuild(root, item.path, item.rebuild)
        if problem:
            return msg("{path}: the rebuild command failed: {problem}", path=item.path, problem=problem[:300])
    return ""


# --------------------------------------------------------------------------- #
# The coordinator
# --------------------------------------------------------------------------- #

async def _tests_verdict(root: Path, paths: list[str], hooks: MergeHooks, writes: list[_Write],
                         previous: dict[Path, bytes | None], outcome: RunOutcome) -> bool:
    """Runs the tests of the touched files; False (the run rolled back) when they fail and did not fail before."""
    if hooks.tests is None or not paths:                     # nothing written: the project already held the run
        return True
    after = await hooks.tests(root, paths)
    outcome.tests = after.detail
    if after.status != FAILED:
        return True
    await asyncio.to_thread(_restore, previous)
    before = await hooks.tests(root, paths)
    if before.status == FAILED and after.failing and set(after.failing) <= set(before.failing):
        await asyncio.to_thread(_write_all, writes, None)
        if not await _rebuild(root, writes, hooks):
            outcome.note = msg("the same tests failed before the merge")
            return True
        await asyncio.to_thread(_restore, previous)
    outcome.reason = msg("the tests failed after the merge (it was undone): {tests}", tests=after.detail[:500])
    outcome.conflict = "\n".join(after.failing[:10])
    return False


async def merge_runs(root: Path | str, runs: list[MergeRun], hooks: MergeHooks | None = None,
                     chosen: list[str] | None = None) -> MergeReport:
    """Merges the runs into the project one at a time (module docstring); the report says what happened to each."""
    root = Path(root).resolve()
    hooks = hooks or MergeHooks()
    git = await asyncio.to_thread(is_git_repository, root)
    ordered = plan_order(runs, chosen)
    report = MergeReport(str(root), order=[run.id for run in ordered])
    merger = _RunMerger(root, hooks, git, await asyncio.to_thread(rules.load_rules, root), {}, {})
    for number, run in enumerate(ordered, 1):
        if hooks.status is not None:
            await hooks.status(msg("Merging run {number} of {count}: {task}", number=number, count=len(ordered),
                                   task=run.task[:80]))
        outcome = RunOutcome(run.id, run.task)
        report.outcomes.append(outcome)
        try:
            writes = [item for change in run.changes if (item := await merger.plan_file(run, change)) is not None]
            previous = await asyncio.to_thread(_write_all, writes, hooks.before_write)
        except LeftForUser as left:
            outcome.reason, outcome.conflict = left.reason, left.conflict
            continue
        problem = await _rebuild(root, writes, hooks)
        if problem:
            await asyncio.to_thread(_restore, previous)
            outcome.reason = problem
            continue
        paths = [item.path for item in writes]
        if not await _tests_verdict(root, paths, hooks, writes, previous, outcome):
            continue
        outcome.files = [FileMerge(item.path, item.how) for item in writes]
        outcome.status = RESOLVED if any(item.how in RESOLVED_HOW for item in writes) else MERGED
        for item in writes:
            merger.intents.setdefault(item.path, []).append(run.task[:300])
    report.engine = (GIT if git else TEXT) if report.merged else ""
    return report


__all__ = ["FAILED", "LEFT", "MergeHooks", "NONE", "PASSED", "RelatedTests", "merge_runs"]
