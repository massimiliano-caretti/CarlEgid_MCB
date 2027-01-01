"""
Dynamic safety net against deletions the static rules cannot see (settings: safety.deletion_snapshot).

The destructive guard (destructive_guard.py) reads shell lines and the AST of Python code, but a script can delete
through getattr / exec / base64, a build tool, a Makefile, node -e, a test suite... So before a command or a script
runs with WRITE access to the user's trees (the open project, the chat's working folder, the approved outside paths)
a cheap snapshot of those trees is taken, and after it ends everything that disappeared without approval is put back.

  take_snapshot()   walks the trees once (os.scandir) and hard-links every file into
                    data/deletion_snapshots/<id>/<root>/<relative path> (os.link: no data copied, only a directory
                    entry; the manifest keeps inode / size / mtime / mode of every file, folder and symbolic link).
                    Skipped: CarlEgid's own folders (scripts/, logs/, scratch/ of the chat, the data folder), the
                    regenerated caches of safety.deletion_snapshot_skip (.git internals, __pycache__, node_modules,
                    .venv, ...) and build/ dist/ when the project's git ignores them. A tree on another file system
                    than the data folder is copied instead, within safety.deletion_snapshot_max_bytes. Beyond
                    safety.deletion_snapshot_max_files entries, the copy budget or safety.deletion_snapshot_max_seconds
                    the snapshot is INCOMPLETE: the caller must ask the user before running without protection
                    (open_net), never silently.
  settle()          walks the trees again. For every entry of the manifest that is gone:
                      - approved by the user (the destructive confirmation named it, or confirmed a delete whose
                        targets could not be known): moved from the snapshot into the trash (engine/storage/trash.py)
                        so it stays recoverable for safety.trash_days;
                      - CarlEgid's own (created in this turn: user_files.created_this_turn): nothing;
                      - moved inside the user's trees (the same inode exists under another name there): nothing,
                        the content is preserved (reported);
                      - otherwise RESTORED from the snapshot (folders recreated with their mode, files linked back,
                        symbolic links recreated), and reported.
                    A file still there but EMPTIED (it had content, now 0 bytes) is restored too when the snapshot
                    holds the old content (the file was replaced, or the tree was copied); emptied in place (same
                    inode, the hard link shares the emptied data) it cannot be, and it is reported as such.
                    New files are recorded as created by CarlEgid in this turn (user_files.note_created). The
                    snapshot folder is then removed (it is CarlEgid's own).

Measured cost (tests/test_nodelete_snapshot_cost.py, 20 000 files in 400 folders): a few hundred milliseconds for
snapshot + settle on an SSD, no data copied (hard links). The limits keep it bounded on any machine.

Runs in parallel on the same trees: a missing file newer than the start of another snapshot still running on an
overlapping tree is left to that run (it is most likely that run's own temporary file).
"""

from __future__ import annotations

import logging
import os
import shutil
import stat
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from engine.core.ids import new_id
from engine.core.service_views import SettingsView
from engine.security.guards import snapshot_names

logger = logging.getLogger(__name__)

KIND_FILE, KIND_DIR, KIND_LINK = "f", "d", "l"
BUILD_NAMES = ("build", "dist")
MAX_REPORTED = 20

_active_lock = threading.Lock()
_active: dict[str, tuple[list[Path], int]] = {}             # snapshot id -> (roots, start time ns)


@dataclass(slots=True)
class Entry:
    kind: str
    mode: int
    size: int = 0
    ino: int = 0
    dev: int = 0
    mtime_ns: int = 0
    target: str = ""                 # symbolic links
    copy: str = ""                   # where the snapshot keeps the file ("" = not kept)
    hardlink: bool = False           # the copy is a hard link (shares the data: an in-place truncation empties it too)


@dataclass
class Approved:
    """What the user explicitly confirmed deleting for this call."""
    paths: list[Path] = field(default_factory=list)
    everything: bool = False         # a confirmed delete whose targets could not be known in advance

    def covers(self, path: Path) -> bool:
        if self.everything:
            return True
        return any(path == root or path.is_relative_to(root) for root in self.paths)


@dataclass
class Snapshot:
    id: str
    store: Path
    roots: list[Path]
    entries: dict[str, Entry] = field(default_factory=dict)
    complete: bool = True
    reason: str = ""
    files: int = 0
    linked: int = 0
    copied_bytes: int = 0
    seconds: float = 0.0
    started_ns: int = 0
    skip: list[str] = field(default_factory=list)
    excluded: list[Path] = field(default_factory=list)
    skip_ignored_build: bool = True


@dataclass
class Outcome:
    restored: list[str] = field(default_factory=list)
    trashed: list[str] = field(default_factory=list)
    moved: list[str] = field(default_factory=list)
    emptied_lost: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    in_git: list[str] = field(default_factory=list)       # removed by a git command, content still in the repository
    created: int = 0
    seconds: float = 0.0

    @property
    def anything(self) -> bool:
        return bool(self.restored or self.trashed or self.emptied_lost or self.failed)

    def note(self) -> str:
        """Plain English for the model ("" = nothing to say: the prompt is unchanged)."""
        parts = []
        if self.restored:
            parts.append(f"CarlEgid RESTORED {len(self.restored)} file(s)/folder(s) this command deleted or emptied without "
                         "the user's consent: " + ", ".join(self.restored[:MAX_REPORTED])
                         + (" ..." if len(self.restored) > MAX_REPORTED else "")
                         + ". Never deleted without an explicit confirmation: no other command or script; a move is "
                           "refactor(action='move'); if a delete is really needed, say so and let the user confirm it")
        if self.trashed:
            parts.append(f"{len(self.trashed)} approved delete(s) kept in CarlEgid's trash (recoverable): "
                         + ", ".join(self.trashed[:MAX_REPORTED]))
        if self.emptied_lost:
            parts.append("emptied in place, NOT recoverable by the snapshot: " + ", ".join(self.emptied_lost[:MAX_REPORTED]))
        if self.failed:
            parts.append("could not be restored: " + ", ".join(self.failed[:MAX_REPORTED]))
        return "[deletion guard: " + " | ".join(parts) + "]" if parts else ""


# --------------------------------------------------------------------------- #
# Walking
# --------------------------------------------------------------------------- #

def _skipped(path: str, name: str, skip_names: set[str], skip_paths: list[str]) -> bool:
    if name in skip_names:
        return True
    return any(path.endswith(suffix) for suffix in skip_paths)


def _git_ignored(folder: str) -> bool:
    from engine.sandbox.git_safety import git_argv     # no repository-set hook or fsmonitor runs (review 2026-10-29)

    parent, name = os.path.split(folder)
    try:
        done = subprocess.run(git_argv(parent, "check-ignore", "-q", "--", name + "/"),
                              capture_output=True, timeout=5, env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})
        return done.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _split_skip(skip: Iterable[str]) -> tuple[set[str], list[str]]:
    """Folder names, and relative paths as path suffixes ("/target/debug")."""
    names, paths = set(), []
    for item in skip or ():
        text = str(item).strip().strip("/")
        if not text:
            continue
        if "/" in text:
            paths.append(os.sep + text.replace("/", os.sep))
        else:
            names.add(text)
    return names, paths


def _walk(root: Path, skip: list[str], excluded: list[Path], skip_ignored_build: bool,
          visit: Callable[[str, os.stat_result], bool]) -> bool:
    """
    Calls visit(path, lstat) for the root and everything under it (paths as strings: a tree of 100 000 entries is
    walked without building Path objects); False from visit stops the walk.
    """
    names, suffixes = _split_skip(skip)
    own = {str(path) for path in excluded}
    top = str(root)
    try:
        info = os.lstat(top)
    except OSError:
        return True
    if not visit(top, info):
        return False
    if not stat.S_ISDIR(info.st_mode):
        return True
    stack = [top]
    while stack:
        folder = stack.pop()
        try:
            iterator = os.scandir(folder)
        except OSError:
            continue
        with iterator:
            for entry in iterator:
                path = entry.path
                if _skipped(path, entry.name, names, suffixes) or path in own:
                    continue
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                is_dir = stat.S_ISDIR(info.st_mode)
                if is_dir and skip_ignored_build and entry.name in BUILD_NAMES and _git_ignored(path):
                    continue
                if not visit(path, info):
                    return False
                if is_dir:
                    stack.append(path)
    return True


def _normal_roots(roots: Iterable[Path | str | None]) -> list[Path]:
    result: list[Path] = []
    for raw in roots:
        if not raw:
            continue
        path = Path(os.path.realpath(os.path.expanduser(str(raw))))
        if not os.path.lexists(path) or path == Path(path.anchor):
            continue
        if any(path == kept or path.is_relative_to(kept) for kept in result):
            continue
        result = [kept for kept in result if not kept.is_relative_to(path)] + [path]
    return result


# --------------------------------------------------------------------------- #
# Snapshot
# --------------------------------------------------------------------------- #

def pick_store(candidates: Iterable[Path], roots: list[Path]) -> Path:
    """
    Where the snapshot lives: the first candidate that is NOT inside a watched tree (a project that contains
    CarlEgid's data folder must not see the copies: a test runner or a search would find them), preferring one on
    the same file system as the trees (hard links instead of copies).
    """
    options = [Path(os.path.realpath(c)) for c in candidates]
    outside = [c for c in options if not any(c == r or c.is_relative_to(r) for r in roots)]
    if not outside:
        return options[-1]

    def device(path: Path) -> int | None:
        probe = path
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        try:
            return os.stat(probe).st_dev
        except OSError:
            return None

    wanted = {device(r) for r in roots}
    return next((c for c in outside if device(c) in wanted), outside[0])


def store_problem(folder: Path) -> str:
    """
    Why the snapshots must not be kept in `folder` ("" = safe). Another account must not be able to change them: it
    could read the user's files through them, or swap a copy so that settle() "restores" its own content into the
    user's project. Every folder from `folder` up to the first one owned by root must be this account's and not
    writable by everyone (the fallback in the shared temp folder could have been created by someone else first).
    POSIX only; the path is a real path (pick_store), so a symbolic link planted on the way is judged by its target.
    """
    if not hasattr(os, "getuid"):
        return ""
    uid = os.getuid()
    probe = Path(os.path.realpath(folder))
    while True:
        try:
            info = os.stat(probe)
        except OSError as exc:
            return f"snapshot folder not checked: {exc.strerror or exc}"
        if info.st_uid == 0:
            world_writable = info.st_mode & stat.S_IWOTH and not info.st_mode & stat.S_ISVTX
            return f"{probe} is writable by every account" if world_writable else ""
        if info.st_uid != uid:
            return f"the snapshot folder {probe} belongs to another account"
        if info.st_mode & stat.S_IWOTH:
            return f"the snapshot folder {probe} is writable by every account"
        if probe == probe.parent:
            return ""
        probe = probe.parent


def take_snapshot(roots: Iterable[Path | str | None], store_root: Path | list[Path], *, max_files: int = 100_000,
                  max_bytes: int = 256 * 1024 * 1024, max_seconds: float = 20.0, skip: list[str] | None = None,
                  excluded: Iterable[Path] = (), skip_ignored_build: bool = True) -> Snapshot:
    """Hard-link (or, on another file system, copy) snapshot of the trees; see the module docstring."""
    started = time.monotonic()
    snapshot_id = new_id()
    normal = _normal_roots(roots)
    store = pick_store(store_root if isinstance(store_root, list) else [Path(store_root)], normal) / snapshot_id
    own = [Path(os.path.realpath(p)) for p in excluded]
    snapshot = Snapshot(snapshot_id, store, normal, started_ns=time.time_ns(), skip=list(skip or []), excluded=own,
                        skip_ignored_build=skip_ignored_build)
    if not normal:
        return snapshot
    store.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    problem = store_problem(store.parent)
    if problem:
        snapshot.complete, snapshot.reason = False, problem
        return snapshot
    store.mkdir(mode=0o700)
    snapshot_names.hold(snapshot_id, normal, store)
    store_dev = os.stat(store).st_dev
    deadline = started + float(max_seconds)
    made: set[str] = set()

    def stop(reason: str) -> bool:
        snapshot.complete, snapshot.reason = False, reason
        return False

    for index, root in enumerate(normal):
        base_text, root_text = str(store / str(index)), str(root)
        root_length = len(root_text) + 1

        def visit(key: str, info: os.stat_result, base_text: str = base_text, root_text: str = root_text,
                  root_length: int = root_length) -> bool:
            snapshot.files += 1
            if snapshot.files > max_files:
                return stop(f"more than {max_files} files and folders")
            if snapshot.files % 512 == 0 and time.monotonic() > deadline:
                return stop(f"longer than {max_seconds:g} s")
            mode = info.st_mode
            if stat.S_ISDIR(mode):
                snapshot.entries[key] = Entry(KIND_DIR, stat.S_IMODE(mode), 0, info.st_ino, info.st_dev, info.st_mtime_ns)
                return True
            if stat.S_ISLNK(mode):
                try:
                    target = os.readlink(key)
                except OSError:
                    return True
                snapshot.entries[key] = Entry(KIND_LINK, 0, 0, info.st_ino, info.st_dev, info.st_mtime_ns, target)
                return True
            if not stat.S_ISREG(mode):
                return True                                    # sockets, fifos, devices: nothing to keep
            relative = key[root_length:] if key != root_text else os.path.basename(key)
            copy = os.path.join(base_text, relative)
            folder = os.path.dirname(copy)
            if folder not in made:
                os.makedirs(folder, exist_ok=True)
                made.add(folder)
            linked = False
            if info.st_dev == store_dev:
                try:
                    os.link(key, copy, follow_symlinks=False)
                    linked = True
                except (OSError, NotImplementedError):         # Windows: follow_symlinks unsupported -> a copy
                    linked = False
            if not linked:
                if snapshot.copied_bytes + info.st_size > max_bytes:
                    return stop("folder on another disk, too large to copy")
                try:
                    shutil.copy2(key, copy, follow_symlinks=False)
                except OSError as exc:
                    return stop(f"cannot keep {key}: {exc.strerror or exc}")
                snapshot.copied_bytes += info.st_size
            else:
                snapshot.linked += 1
            snapshot.entries[key] = Entry(KIND_FILE, stat.S_IMODE(mode), info.st_size, info.st_ino, info.st_dev,
                                          info.st_mtime_ns, "", copy, linked)
            return True

        if not _walk(root, snapshot.skip, own, skip_ignored_build, visit):
            break
    snapshot.seconds = time.monotonic() - started
    if not snapshot.complete:
        discard(snapshot)
        return snapshot
    with _active_lock:
        _active[snapshot.id] = (normal, snapshot.started_ns)
    logger.debug("Deletion snapshot %s: %d entries (%d linked, %d bytes copied) in %.2fs", snapshot.id,
                 len(snapshot.entries), snapshot.linked, snapshot.copied_bytes, snapshot.seconds)
    return snapshot


def discard(snapshot: Snapshot) -> None:
    with _active_lock:
        _active.pop(snapshot.id, None)
    shutil.rmtree(snapshot.store, ignore_errors=True)
    snapshot_names.release(snapshot.id)
    try:
        snapshot.store.parent.rmdir()                          # an empty fallback folder (~/.cache, /tmp) goes too
    except OSError:
        pass


def _concurrent_start(snapshot: Snapshot) -> int | None:
    """Start time of the earliest OTHER snapshot still running on an overlapping tree."""
    with _active_lock:
        starts = [start for other, (roots, start) in _active.items() if other != snapshot.id and any(
            a == b or a.is_relative_to(b) or b.is_relative_to(a) for a in roots for b in snapshot.roots)]
    return min(starts) if starts else None


# --------------------------------------------------------------------------- #
# After the run
# --------------------------------------------------------------------------- #

def _unlinked(path: Path, roots: list[Path]) -> None:
    """Raises unless `path` is inside a root with no symbolic link on the way: a run that replaced a folder with a
    link (rm -rf proj/x && ln -s ~/.ssh proj/x) must not make the restore write through it (review 2026-10-29)."""
    if os.path.realpath(path) != str(path) or not any(path.is_relative_to(root) for root in roots):
        raise OSError(f"a symbolic link now on the way to {path}, not restored")


def _restore_entry(path: Path, item: Entry, roots: list[Path]) -> None:
    roots = [*roots, path.parent] if path in roots else roots          # a deleted root itself: its parent is real
    _unlinked(path.parent, roots)
    if item.kind == KIND_DIR:
        path.mkdir(parents=True, exist_ok=True)
        _unlinked(path, roots)
        try:
            os.chmod(path, item.mode)
        except OSError:
            pass
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    _unlinked(path.parent, roots)
    if item.kind == KIND_LINK:
        os.symlink(item.target, path)
        return
    if not item.copy or not os.path.lexists(item.copy):
        raise FileNotFoundError(item.copy or str(path))
    try:
        os.link(item.copy, path, follow_symlinks=False)
    except (OSError, NotImplementedError):
        shutil.copy2(item.copy, path, follow_symlinks=False)


def _replace_content(path: Path, item: Entry) -> None:
    """Puts the snapshot's content back over a file that was replaced by an empty one."""
    temporary = path.with_name(f".{path.name}.carlegid-restore-{os.getpid()}")
    shutil.copy2(item.copy, temporary, follow_symlinks=False)
    os.replace(temporary, path)


def settle(snapshot: Snapshot, *, approved: Approved | None = None, owned: Callable[[Path], bool] | None = None,
           keep_in_trash: Callable[[Path, Path], bool] | None = None,
           note_new: Callable[[list[Path]], None] | None = None,
           in_history: Callable[[list[tuple[str, str]]], set[str]] | None = None) -> Outcome:
    """
    Compares the trees with the snapshot and repairs what was lost without approval (see the module docstring).
    keep_in_trash(original, staged copy) moves an approved delete's copy into the trash (True = kept).
    in_history([(original, copy)]) -> originals whose exact content git still holds: for a git command (a branch
    switch, a stash, a pull) those are what git itself moves around, recoverable from the repository, not restored.
    """
    started = time.monotonic()
    outcome = Outcome()
    approved = approved or Approved()
    owned = owned or (lambda path: False)
    try:
        if not snapshot.complete or not snapshot.roots:
            return outcome
        present: dict[str, os.stat_result] = {}
        inodes: dict[tuple[int, int], str] = {}

        def visit(key: str, info: os.stat_result) -> bool:
            present[key] = info
            if stat.S_ISREG(info.st_mode):
                inodes[(info.st_dev, info.st_ino)] = key
            return True

        for root in snapshot.roots:
            _walk(root, snapshot.skip, snapshot.excluded, snapshot.skip_ignored_build, visit)
        concurrent = _concurrent_start(snapshot)
        missing = sorted((key for key in snapshot.entries if key not in present), key=lambda k: (k.count(os.sep), k))
        missing_set = set(missing)
        trash_groups: dict[str, list[str]] = {}
        kept_by_git: set[str] = set()
        if in_history is not None:
            files = [(key, snapshot.entries[key].copy) for key in missing if snapshot.entries[key].kind == KIND_FILE
                     and snapshot.entries[key].copy and not approved.covers(Path(key))]
            kept_by_git = in_history(files) if files else set()
            outcome.in_git = sorted(kept_by_git)
        for key in missing:
            path = Path(key)
            item = snapshot.entries[key]
            if approved.covers(path):
                top = path
                while str(top.parent) in missing_set and approved.covers(top.parent):
                    top = top.parent
                trash_groups.setdefault(str(top), []).append(key)
                continue
            if owned(path) or key in kept_by_git or snapshot_names.removed_by_edit(snapshot.id, key):
                continue
            if item.kind == KIND_DIR and kept_by_git:
                inside = [other for other in missing_set if other.startswith(key + os.sep)]
                if any(other in kept_by_git for other in inside) and all(
                        other in kept_by_git or snapshot.entries[other].kind == KIND_DIR for other in inside):
                    continue                                   # a folder git emptied (e.g. a branch switch)
            if concurrent is not None and item.mtime_ns >= concurrent:
                continue                                       # most likely a parallel run's own temporary file
            if item.kind == KIND_FILE and (item.dev, item.ino) in inodes:
                elsewhere = Path(inodes[(item.dev, item.ino)])
                if not owned(elsewhere):
                    outcome.moved.append(f"{key} -> {elsewhere}")
                    continue
            try:
                _restore_entry(path, item, snapshot.roots)
                if item.kind != KIND_DIR or not any(other.startswith(key + os.sep) for other in missing_set):
                    outcome.restored.append(key)
            except OSError as exc:
                outcome.failed.append(f"{key} ({exc.strerror or exc})")
        # Emptied files: content > 0 before, 0 bytes now
        for key, item in snapshot.entries.items():
            if item.kind != KIND_FILE or item.size == 0 or key not in present:
                continue
            info = present[key]
            if not stat.S_ISREG(info.st_mode) or info.st_size != 0:
                continue
            path = Path(key)
            if approved.covers(path) or owned(path) or snapshot_names.emptied_by_edit(snapshot.id, key):
                continue
            if item.hardlink and (info.st_dev, info.st_ino) == (item.dev, item.ino):
                outcome.emptied_lost.append(key)
                continue
            try:
                _replace_content(path, item)
                outcome.restored.append(key)
            except OSError as exc:
                outcome.failed.append(f"{key} ({exc.strerror or exc})")
        # Approved deletes: their snapshot copies go to the trash, one entry per top folder / file
        for top, keys in trash_groups.items():
            if keep_in_trash is None:
                break
            staged = snapshot.store / "_trash" / new_id() / Path(top).name
            try:
                top_path = Path(top)
                for key in keys:
                    item = snapshot.entries[key]
                    target = staged / Path(key).relative_to(top_path) if key != top else staged
                    if item.kind == KIND_DIR:
                        target.mkdir(parents=True, exist_ok=True)
                    elif item.kind == KIND_LINK:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        os.symlink(item.target, target)
                    elif item.copy and os.path.lexists(item.copy):
                        target.parent.mkdir(parents=True, exist_ok=True)
                        os.rename(item.copy, target)
                if os.path.lexists(staged) and keep_in_trash(top_path, staged):
                    outcome.trashed.append(top)
            except OSError as exc:
                logger.warning("Deletion snapshot: approved delete of %s not kept in the trash: %s", top, exc)
        # New paths: created by this command (CarlEgid's own for the rest of the turn)
        if note_new is not None:
            new = [Path(key) for key in present if key not in snapshot.entries]
            outcome.created = len(new)
            if new:
                note_new(new)
    finally:
        discard(snapshot)
        outcome.seconds = time.monotonic() - started
    if outcome.anything:
        logger.warning("Deletion guard: restored %d, trashed %d, emptied (lost) %d, failed %d",
                       len(outcome.restored), len(outcome.trashed), len(outcome.emptied_lost), len(outcome.failed))
    return outcome


def store_roots_for(services: SettingsView) -> list[Path]:
    """
    Candidate places of the snapshots, in order: data/deletion_snapshots, then (for a project that contains the data
    folder) a folder of this installation in ~/.cache and in the temp folder. All are CarlEgid's own, hidden from the
    task sandbox (HOME and /tmp are private there).
    """
    import hashlib
    import tempfile

    from engine.security.guards.user_files import SNAPSHOT_FOLDER

    from engine.storage.temporary_chat import current
    temporary = current()
    if temporary is not None:                        # a temporary chat's run: inside its TEMPORARY_CHAT folder only
        return [temporary.root / SNAPSHOT_FOLDER]
    data = Path(services.settings.paths.data_dir)
    tag = hashlib.sha256(str(Path(os.path.realpath(data))).encode()).hexdigest()[:10]
    user = os.getuid() if hasattr(os, "getuid") else 0
    return [data / SNAPSHOT_FOLDER, Path.home() / ".cache" / "carlegid" / SNAPSHOT_FOLDER / tag,
            Path(tempfile.gettempdir()) / f"carlegid-{user}-{SNAPSHOT_FOLDER}" / tag]


def store_root_for(services: SettingsView) -> Path:
    return store_roots_for(services)[0]


def clean_stale(services: SettingsView) -> None:
    """At start-up: snapshots left by a crash are CarlEgid's own and can go (nothing was settled from them)."""
    for root in store_roots_for(services):
        if root.is_dir():
            shutil.rmtree(root, ignore_errors=True)
