"""
Isolated copies of the open project ("worktrees") for the Arena and the isolated delegation.

An attempt must be able to change the project freely without touching the real one:
  - git repository  -> `git worktree add` on a new branch carlegid/arena-<group>-<n>; the
                       uncommitted changes of the project are copied over, so the attempt
                       starts from what the user sees, not from the last commit
  - other folder    -> copy of the tree in data/worktrees/, skipping dependencies, caches,
                       virtual environments and large files
In both cases the environments of the project (.venv, venv, env, node_modules) are linked,
not copied: the tests of the copy use the same interpreter and packages. A project can also declare, in
CarlEgid.md, ignored files to copy and a setup command run once in each copy (engine/coding/workspace/copy_setup.py:
create(context=...) applies it before the baseline; nothing declared = the copy is made exactly as above).

When the work is finished the changes are collected as a list of FileChange (content before
and after, with the hash of the starting version) and the worktree is removed. Worktrees left by
an engine that stopped halfway are removed at start-up (cleanup_stale).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path

from engine.coding.workspace.paths import IGNORED_DIRS
from engine.core.ids import is_valid_id, safe_child
from engine.core import foreign_dirs

logger = logging.getLogger(__name__)

BRANCH_PREFIX = "carlegid/arena-"
METADATA_FILE = "worktree.json"
TREE_FOLDER = "tree"
LINKED_ENV_DIRS = (".venv", "venv", "env", "node_modules")
EXCLUDED_DIRS = IGNORED_DIRS | {"htmlcov", ".eggs", ".coverage_html", ".ipynb_checkpoints"}
EXCLUDED_SUFFIXES = (".pyc", ".pyo", ".so", ".o", ".a", ".class", ".egg-info", ".log", ".sqlite3", ".db")
MAX_COPY_FILE_BYTES = 5 * 1024 * 1024          # larger files are not copied (datasets, models, media)
MAX_COPY_TOTAL_BYTES = 400 * 1024 * 1024       # beyond this the project is too big to duplicate
MAX_CHANGE_FILE_BYTES = 1024 * 1024            # changed files larger than this are not carried back
GIT_TIMEOUT_S = 120


class WorktreeError(RuntimeError):
    pass


@dataclass
class FileChange:
    path: str                       # relative to the project root (POSIX separators)
    before: str | None              # content in the project when the attempt started (None = file did not exist)
    after: str | None               # content produced by the attempt (None = file deleted)
    before_hash: str = ""           # sha1 of the starting content ("" = did not exist)

    @property
    def status(self) -> str:
        return "added" if self.before is None else ("deleted" if self.after is None else "modified")


@dataclass
class Worktree:
    group: str                      # e.g. the arena identifier
    number: int                     # attempt number inside the group
    path: Path                      # root of the copy (where the agent works)
    source: Path                    # real project
    kind: str = "copy"              # "git" | "copy"
    branch: str = ""
    baseline: dict[str, str] = field(default_factory=dict)   # relative path -> sha1 at creation
    setup: str = ""                 # setup of the copy (copy_setup.py): "" none declared | ok | pending | failed | skipped
    left: bool = False              # a chat's copy kept while the chat works in its real folder again (chat_worktree.leave)
    base: str = ""                  # the commit a named branch started from (create(branch=...): `carlegid batch`)
    pinned: bool = False            # started at exactly `base` (create(start=...): a project's fixed base), nothing
                                    # of the folder overlaid; its changes' `before` is the content at that commit
    given: dict[str, str | None] = field(default_factory=dict)   # the earlier work written into the copy before its
                                    # attempt (rebaseline): path -> text, None = deleted. In memory only

    def to_json(self) -> dict:
        data = asdict(self)
        data.update(path=str(self.path), source=str(self.source))
        data.pop("given")                                     # whole texts, needed only while the attempt runs
        return data

    @classmethod
    def from_json(cls, data: dict) -> "Worktree":
        return cls(group=data["group"], number=int(data["number"]), path=Path(data["path"]), source=Path(data["source"]),
                   kind=data.get("kind", "copy"), branch=data.get("branch", ""), baseline=dict(data.get("baseline") or {}),
                   setup=str(data.get("setup") or ""), left=bool(data.get("left", False)),
                   base=str(data.get("base") or ""), pinned=bool(data.get("pinned", False)))


def file_hash(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def text_hash(text: str | None) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest() if text is not None else ""


def _excluded(relative: Path) -> bool:
    parts = relative.parts
    if any(part in EXCLUDED_DIRS or part.endswith(".egg-info") for part in parts[:-1]):
        return True
    return relative.name.endswith(EXCLUDED_SUFFIXES) or relative.name in {".git", ".DS_Store", ".carlegid_junit.xml"}


def walk_project(root: Path) -> list[Path]:
    """Files of the project worth copying/comparing (relative paths); symbolic links are not followed."""
    found: list[Path] = []
    for directory, subdirs, files in foreign_dirs.walk(root, followlinks=False):
        current = Path(directory)
        subdirs[:] = [d for d in subdirs if d not in EXCLUDED_DIRS and not d.endswith(".egg-info")
                      and not (current / d).is_symlink()]
        for name in files:
            full = current / name
            relative = full.relative_to(root)
            if full.is_symlink() or _excluded(relative):
                continue
            found.append(relative)
    return sorted(found)


async def _git(args: list[str], cwd: Path) -> tuple[int, str]:
    from engine.sandbox.git_safety import git_argv_async

    # The repository's own config never runs programs (fsmonitor, hooks, filters, textconv...)
    from engine.core.platform import spawn

    process = await spawn.start(                        # off the loop (PERF1)
        *await git_argv_async(cwd, *args, cwd_option=False), cwd=cwd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=GIT_TIMEOUT_S)
    except asyncio.TimeoutError:
        from engine.coding.analysis.diagnostics import kill_and_reap
        await kill_and_reap(process)                  # killed and waited for: no zombie, no git still running
        return -1, f"git {args[0] if args else ''} timed out after {GIT_TIMEOUT_S} s"
    except asyncio.CancelledError:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
        raise
    return process.returncode, output.decode(errors="replace")


def is_git_repository(folder: Path) -> bool:
    return (folder / ".git").exists() and shutil.which("git") is not None


class WorktreeManager:
    """Creates, lists and removes the isolated copies under data/worktrees/<group>/<n>/."""

    def __init__(self, root: Path, branch_prefix: str = BRANCH_PREFIX, force_branch_delete: bool = True):
        self._root = root
        self._active_groups: set[str] = set()      # groups in use in this process (never removed as stale)
        self._git_lock = asyncio.Lock()            # git worktree add/remove of parallel runs, one at a time
        # Branch of the git worktrees; force_branch_delete False = a branch with commits not merged is kept on removal
        # (the user-facing chat worktrees: engine/coding/workspace/chat_worktree.py)
        self.branch_prefix = branch_prefix
        self.force_branch_delete = force_branch_delete
        # Setup of the copies (copy_setup.py): one permission dialog at a time per group, and a setup that failed or
        # was not allowed is not tried again for the next copies of the same group
        self._setup_locks: dict[str, asyncio.Lock] = {}
        self._setup_outcomes: dict[str, str] = {}

    @property
    def root(self) -> Path:
        return self._root

    @property
    def active_groups(self) -> frozenset[str]:
        return frozenset(self._active_groups)

    def activate(self, group: str) -> None:
        """Marks a group as in use before its first worktree exists (it is never removed as stale)."""
        self._active_groups.add(group)

    def _slot(self, group: str, number: int) -> Path:
        if not is_valid_id(group):
            raise WorktreeError(f"invalid worktree group: {group!r}")
        return safe_child(self._root, group) / str(int(number))

    # ------------------------------------------------------------------ #
    # Creation
    # ------------------------------------------------------------------ #

    def setup_lock(self, group: str) -> asyncio.Lock:
        return self._setup_locks.setdefault(group, asyncio.Lock())

    def setup_outcome(self, group: str) -> str | None:
        return self._setup_outcomes.get(group)

    def remember_setup(self, group: str, status: str) -> None:
        self._setup_outcomes[group] = status

    async def create(self, source: Path, group: str, number: int, context=None, defer_setup: bool = False,
                     branch: str = "", from_head: bool = False, start: str = "") -> Worktree:
        """
        Isolated copy of `source` (git worktree when possible, otherwise a filtered copy).
        context (the ToolContext of the run that wants the copy): the copy_include / setup of the project are applied
        (copy_setup.py); defer_setup: copy_include only, the setup is left pending for the first turn in the copy.
        Without either, or with nothing declared, the copy is made as always.
        branch: the git worktree's branch is this new branch (a batch item's, `carlegid batch`): never a copy instead,
        WorktreeError when git cannot make it (not a repository, a branch of that name exists); from_head: the copy
        starts from the last commit, without the folder's uncommitted changes (what a pull request is based on).
        start: a commit the git worktree starts from instead of HEAD, nothing of the folder overlaid (a project's fixed
        base, engine/agents/projects/base.py); WorktreeError when git cannot make it (never a copy of the folder,
        which would be another base).
        """
        source = source.resolve()
        if not source.is_dir():
            raise WorktreeError(f"project folder not found: {source}")
        slot = self._slot(group, number)
        if slot.exists():
            await self._remove_slot(slot)
        slot.mkdir(parents=True, exist_ok=True)
        self._active_groups.add(group)
        tree = slot / TREE_FOLDER
        worktree = Worktree(group=group, number=number, path=tree, source=source)
        try:
            created = False
            if is_git_repository(source):
                async with self._git_lock:
                    created = await self._create_git(worktree, branch, from_head, start)
            if branch and not created:
                raise WorktreeError(f"not a git repository: the branch {branch} needs one ({source})")
            if start and not created:
                raise WorktreeError(f"git could not make a worktree at {start[:12]} in {source}")
            if not created:
                worktree.kind, worktree.branch = "copy", ""
                await asyncio.to_thread(self._copy_tree, source, tree)
            self._link_environments(source, tree)
            if context is not None or defer_setup:
                from engine.coding.workspace.copy_setup import prepare_copy
                worktree.setup = await prepare_copy(self, worktree, context, defer_setup=defer_setup)
            worktree.baseline = await asyncio.to_thread(self._hash_tree, tree)
        except BaseException:
            await self._remove_slot(slot, worktree)
            if branch and worktree.branch == branch:        # a named branch is not the manager's prefix: its own -d
                await _git(["branch", "-d", branch], source)  # (just made at HEAD, nothing on it yet)
            raise
        (slot / METADATA_FILE).write_text(json.dumps(worktree.to_json()), encoding="utf-8")
        return worktree

    async def _create_git(self, worktree: Worktree, named: str = "", from_head: bool = False, start: str = "") -> bool:
        source = worktree.source
        branch = named or f"{self.branch_prefix}{worktree.group[:12]}-{worktree.number}"
        if not named:
            # leftover of an interrupted run (kept when it holds commits not merged and the manager does not force)
            await _git(["branch", "-D" if self.force_branch_delete else "-d", branch], source)
        code, output = await _git(["worktree", "add", "-b", branch, str(worktree.path), start or "HEAD"], source)
        if code != 0:
            shutil.rmtree(worktree.path, ignore_errors=True)
            if named or start:                      # a branch asked by name / a fixed base is never replaced by a copy
                raise WorktreeError(f"git could not make the worktree on {branch}: {output.strip()[:300]}")
            logger.info("git worktree not available for %s (%s): copying the folder", source, output.strip()[:200])
            return False
        if named:                                   # the commit the branch starts from (its diff and pull request)
            code, head = await _git(["rev-parse", "HEAD"], worktree.path)
            worktree.base = head.strip() if code == 0 else ""
        if start:                                   # exactly the fixed base: nothing of the folder carried over
            worktree.kind, worktree.branch, worktree.base, worktree.pinned = "git", branch, start, True
            return True
        if from_head:                               # the last commit as it is: nothing of the folder carried over
            worktree.kind, worktree.branch = "git", branch
            return True
        try:
            overlaid = await self._overlay_uncommitted(source, worktree.path)
        except BaseException:
            # the caller only removes the slot: the worktree registration and the branch go here
            await _git(["worktree", "remove", "--force", str(worktree.path)], source)
            await _git(["worktree", "prune"], source)
            await _git(["branch", "-D", branch], source)
            raise
        if not overlaid:
            # without the uncommitted changes the copy would not be the user's project: copy the folder instead
            logger.info("git could not list the uncommitted changes of %s: copying the folder", source)
            await _git(["worktree", "remove", "--force", str(worktree.path)], source)
            await _git(["branch", "-D", branch], source)
            shutil.rmtree(worktree.path, ignore_errors=True)
            if named:
                raise WorktreeError(f"git could not list the uncommitted changes of {source}: {branch} not made")
            return False
        worktree.kind, worktree.branch = "git", branch
        return True

    async def _overlay_uncommitted(self, source: Path, tree: Path) -> bool:
        """Brings the uncommitted changes (modified, deleted, untracked files) of the project into the worktree.
        False when git could not list them (error or timeout)."""
        code, changed = await _git(["diff", "--name-only", "-z", "HEAD"], source)
        if code != 0:
            return False
        code, untracked = await _git(["ls-files", "--others", "--exclude-standard", "-z"], source)
        if code != 0:
            return False
        names = set(foreign_dirs.outside_foreign(source, [name for name in (changed + "\0" + untracked).split("\0")
                                                          if name.strip()]))       # never a foreign folder's

        def copy() -> None:
            for name in names:
                relative = Path(name)
                if relative.is_absolute() or ".." in relative.parts or _excluded(relative):
                    continue
                origin, target = source / relative, tree / relative
                if origin.is_file() and not origin.is_symlink():
                    if origin.stat().st_size > MAX_COPY_FILE_BYTES:
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(origin, target)
                elif not origin.exists() and target.is_file():
                    target.unlink()

        await asyncio.to_thread(copy)
        return True

    @staticmethod
    def _copy_tree(source: Path, tree: Path) -> None:
        total = 0
        tree.mkdir(parents=True, exist_ok=True)
        for relative in walk_project(source):
            origin = source / relative
            size = origin.stat().st_size
            if size > MAX_COPY_FILE_BYTES:
                continue
            total += size
            if total > MAX_COPY_TOTAL_BYTES:
                raise WorktreeError(f"project too large to copy (over {MAX_COPY_TOTAL_BYTES // (1024 * 1024)} MB)")
            target = tree / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(origin, target)

    @staticmethod
    def _link_environments(source: Path, tree: Path) -> None:
        for name in LINKED_ENV_DIRS:
            origin, target = source / name, tree / name
            if origin.is_dir() and not target.exists() and not target.is_symlink():
                try:
                    target.symlink_to(origin, target_is_directory=True)
                except OSError as exc:
                    logger.info("Environment %s not linked: %s", name, exc)

    def hash_tree(self, tree: Path) -> dict[str, str]:
        return self._hash_tree(tree)

    def save(self, worktree: Worktree) -> None:
        """Writes the metadata of the copy again (its baseline or setup status changed)."""
        slot = self._slot(worktree.group, worktree.number)
        (slot / METADATA_FILE).write_text(json.dumps(worktree.to_json()), encoding="utf-8")

    @staticmethod
    def _hash_tree(tree: Path) -> dict[str, str]:
        return {relative.as_posix(): file_hash(tree / relative) for relative in walk_project(tree)}

    # ------------------------------------------------------------------ #
    # Changes
    # ------------------------------------------------------------------ #

    def collect_changes(self, worktree: Worktree) -> tuple[list[FileChange], list[str]]:
        """
        Files changed by the attempt compared with the start: (changes, skipped files).
        Binary or very large files are skipped (they are listed so the user knows).
        `before` is what the attempt started from: the earlier work it was given (rebaseline), else the content at
        its fixed base, else the content of the REAL project now; before_hash is the one at the start, so a
        file the user changed in the meantime is recognised when the change is applied.
        """
        current = self._hash_tree(worktree.path) if worktree.path.is_dir() else {}
        changes: list[FileChange] = []
        skipped: list[str] = []
        for name in sorted(set(current) | set(worktree.baseline)):
            if current.get(name) == worktree.baseline.get(name):
                continue
            after_path = worktree.path / name
            after = read_text(after_path) if name in current else None
            if name in current and after is None:
                skipped.append(name)
                continue
            if name in worktree.baseline and worktree.given.get(name) is not None:     # an earlier task's file
                before = worktree.given[name]
            elif name in worktree.baseline and worktree.pinned:    # what the copy started from: the fixed base
                before = _base_text(worktree, name)
                if before is None:
                    skipped.append(name)
                    continue
            elif name in worktree.baseline:
                before = read_text(worktree.source / name)
                if before is None and (worktree.source / name).exists():
                    skipped.append(name)
                    continue
            else:
                before = None
            changes.append(FileChange(name, before, after, worktree.baseline.get(name, "")))
        return changes, skipped

    def rebaseline(self, worktree: Worktree, given: dict[str, str | None] | None = None) -> None:
        """The current content of the copy becomes its starting point (after its changes were carried back, or after
        earlier work was written into it: `given`, path -> text, which the attempt's changes are then measured
        against, also for files its base commit does not have)."""
        worktree.given = {**worktree.given, **(given or {})}
        worktree.baseline = self._hash_tree(worktree.path) if worktree.path.is_dir() else {}
        self.save(worktree)

    # ------------------------------------------------------------------ #
    # Listing and removal
    # ------------------------------------------------------------------ #

    def list(self, group: str | None = None) -> list[Worktree]:
        result: list[Worktree] = []
        if not self._root.is_dir():
            return result
        for metadata in sorted(self._root.glob(f"{group or '*'}/*/{METADATA_FILE}")):
            try:
                result.append(Worktree.from_json(json.loads(metadata.read_text(encoding="utf-8"))))
            except (OSError, ValueError, KeyError):
                continue
        return result

    async def remove(self, worktree: Worktree) -> None:
        await self._remove_slot(self._slot(worktree.group, worktree.number), worktree)

    async def remove_group(self, group: str) -> None:
        """Removes every worktree of the group (end of an arena)."""
        for worktree in self.list(group):
            await self.remove(worktree)
        folder = safe_child(self._root, group) if is_valid_id(group) else None
        if folder and folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
        self._active_groups.discard(group)
        self._setup_locks.pop(group, None)
        self._setup_outcomes.pop(group, None)

    async def cleanup_stale(self) -> int:
        """Removes the worktrees not in use in this process (left by an engine that stopped). Returns how many."""
        if not self._root.is_dir():
            return 0
        removed = 0
        for folder in list(self._root.iterdir()):
            if not folder.is_dir() or folder.name in self._active_groups:
                continue
            for worktree in self.list(folder.name):
                await self.remove(worktree)
                removed += 1
            shutil.rmtree(folder, ignore_errors=True)
        return removed

    async def _remove_slot(self, slot: Path, worktree: Worktree | None = None) -> None:
        if not slot.resolve().is_relative_to(self._root.resolve()):
            raise WorktreeError(f"refusing to remove a folder outside the worktree area: {slot}")
        if worktree is None and (slot / METADATA_FILE).exists():
            try:
                worktree = Worktree.from_json(json.loads((slot / METADATA_FILE).read_text(encoding="utf-8")))
            except (OSError, ValueError, KeyError):
                worktree = None
        if worktree and worktree.kind == "git" and worktree.source.is_dir():
            async with self._git_lock:
                await _git(["worktree", "remove", "--force", str(worktree.path)], worktree.source)
                await _git(["worktree", "prune"], worktree.source)
                if worktree.branch.startswith(self.branch_prefix):
                    await _git(["branch", "-D" if self.force_branch_delete else "-d", worktree.branch], worktree.source)
        shutil.rmtree(slot, ignore_errors=True)


def _base_text(worktree: Worktree, name: str) -> str | None:
    return commit_text(worktree.source, worktree.base, name)


def commit_text(source: Path, commit: str, name: str) -> str | None:
    """The text of `name` at a commit of the repository (None: not there, binary, too large, or git failed)."""
    import subprocess

    from engine.sandbox.git_safety import git_argv
    try:
        done = subprocess.run(git_argv(source, "cat-file", "blob", f"{commit}:{name}"),
                              capture_output=True, timeout=GIT_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return None
    data = done.stdout
    if done.returncode != 0 or len(data) > MAX_CHANGE_FILE_BYTES or b"\0" in data[:8192]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def read_text(path: Path) -> str | None:
    """Text content of the file, None if missing, binary or too large."""
    try:
        if not path.is_file() or path.stat().st_size > MAX_CHANGE_FILE_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data[:8192]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None
