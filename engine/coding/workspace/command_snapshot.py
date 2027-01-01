"""
Snapshot of a git project before the commands of a turn (run_shell / run_python / shell and python sessions).

The restore points of checkpoints.py record only the files changed by the editing tools; a command or a script can
change anything. So, before the FIRST such call of a turn in a project that is a git repository, the whole working
tree of the project (tracked files with their uncommitted changes AND untracked, not ignored files) is stored as a
commit object, without touching the working tree or the user's index:

    GIT_INDEX_FILE=<temporary file> git read-tree HEAD; git add -A -- <project>; git write-tree; git commit-tree
    git update-ref refs/carlegid/<chat>/<turn>-<token> <commit>

The <token> is the per-turn token of the restore points (checkpoints.CheckpointStore.turn_token): turns without
edits share their restore point's number, so the number alone would let a later turn find the earlier turn's ref and
take no snapshot of its own (undo would then go back too far). Refs of older versions (refs/carlegid/<chat>/<turn>)
stay readable: every snapshot is recorded with its own ref, tree and commit.

undo_changes (action "undo_commands") shows what differs from the snapshot and, after an explicit confirmation,
restores the project as it was before the commands of that turn (files changed or deleted by the commands come
back, files they created are removed). The project's individually ignored files (a local config, a data file; not
whole ignored folders, not sensitive files) are copied beside it within small caps (ignored_snapshot.py): changed or
deleted ones come back, ignored files created since are never removed.

Projects that are NOT git repositories get a bounded FILE snapshot instead (take_file_snapshot): before the first
command of a turn the project's files (ignored folders such as node_modules / .venv / build skipped, see
engine/coding/paths.IGNORED_DIRS) are copied byte for byte into data/checkpoints/<chat>/commands/<turn>/, only when the
project is within agent.command_snapshot_max_mb and agent.command_snapshot_max_files; beyond the caps nothing is copied
and the command result carries a one-line note. undo_commands restores it the same way (changed and deleted files come
back byte-exact, files created since are removed, ignored folders are never touched). Only the last
MAX_FILE_SNAPSHOTS_PER_CHAT file snapshots of a chat are kept.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.coding.workspace.ignored_snapshot import (FOLDER_SUFFIX as IGNORED_SUFFIX, MAX_FILES as IGNORED_MAX_FILES,
                                                       MAX_MB as IGNORED_MAX_MB, drop_ignored_copy, ignored_differences,
                                                       ignored_restore, saved_paths, take_ignored_copy)
from engine.core.atomic_write import note_removed, remove_file
from engine.core.ids import utc_now_iso
from engine.core import foreign_dirs

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

GIT_TIMEOUT_S = 60
REF_PREFIX = "refs/carlegid"
SNAPSHOT_IDENTITY = {"GIT_AUTHOR_NAME": "CarlEgid", "GIT_AUTHOR_EMAIL": "carlegid@localhost",
                     "GIT_COMMITTER_NAME": "CarlEgid", "GIT_COMMITTER_EMAIL": "carlegid@localhost"}
MAX_PREVIEW_LINES = 40
FILE_SNAPSHOT_KIND = "files"
FILE_SNAPSHOT_FOLDER = "commands"              # inside data/checkpoints/<chat>/
FILE_SNAPSHOT_MANIFEST = "manifest.json"
MAX_FILE_SNAPSHOTS_PER_CHAT = 3
DEFAULT_MAX_MB = 50
DEFAULT_MAX_FILES = 5000
COMPARE_CHUNK = 1 << 20


def _safe(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", str(text or "x"))[:80] or "x"


def _git(cwd: Path, *args: str, index_file: str | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C", **SNAPSHOT_IDENTITY}
    if index_file:
        env["GIT_INDEX_FILE"] = index_file
    from engine.sandbox.git_safety import git_argv

    # The repository's own config never runs programs (fsmonitor, hooks, clean/smudge filters, textconv...)
    return subprocess.run(git_argv(cwd, *args, cwd_option=False), cwd=str(cwd), capture_output=True, text=True,
                          timeout=GIT_TIMEOUT_S, env=env)


def repo_of(root: Path) -> tuple[Path, str] | None:
    """(top level of the repository, pathspec of the project inside it) or None when not a git work tree."""
    try:
        done = _git(root, "rev-parse", "--show-toplevel")
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0 or not done.stdout.strip():
        return None
    top = Path(done.stdout.strip()).resolve()
    try:
        relative = Path(root).resolve().relative_to(top).as_posix()
    except ValueError:
        return None
    return top, (relative if relative not in ("", ".") else ".")


def _has_head(top: Path) -> bool:
    return _git(top, "rev-parse", "--verify", "-q", "HEAD").returncode == 0


def _worktree_tree(top: Path, pathspec: str) -> str:
    """Tree object of the working tree as it is now (temporary index: the user's index is not touched)."""
    handle, index_file = tempfile.mkstemp(prefix="carlegid-index-")
    os.close(handle)
    os.unlink(index_file)                    # git creates it (an empty file is not a valid index)
    try:
        read = _git(top, "read-tree", "HEAD", index_file=index_file) if _has_head(top) else \
            _git(top, "read-tree", "--empty", index_file=index_file)
        if read.returncode != 0:
            raise RuntimeError(read.stderr.strip()[:300] or "git read-tree failed")
        added = _git(top, "add", "-A", "--", pathspec, index_file=index_file)
        if added.returncode != 0:
            raise RuntimeError(added.stderr.strip()[:300] or "git add failed")
        tree = _git(top, "write-tree", index_file=index_file)
        if tree.returncode != 0:
            raise RuntimeError(tree.stderr.strip()[:300] or "git write-tree failed")
        return tree.stdout.strip()
    finally:
        Path(index_file).unlink(missing_ok=True)


def take_snapshot(root: Path, conversation_id: str, turn: str, label: str = "",
                  repo: tuple[Path, str] | None = None, token: str = "") -> dict[str, Any] | None:
    """
    Stores the working tree of the project under refs/carlegid/<chat>/<turn>-<token> (<turn> alone without a token).
    None when not a git project or when this turn already has its snapshot.
    """
    repo = repo or repo_of(Path(root))
    if repo is None:
        return None
    top, pathspec = repo
    ref = f"{REF_PREFIX}/{_safe(conversation_id)}/{_safe(f'{turn}-{token}' if token else turn)}"
    existing = _git(top, "rev-parse", "--verify", "-q", ref)
    if existing.returncode == 0:
        return None                                              # this turn already has its snapshot
    tree = _worktree_tree(top, pathspec)
    parents = ["-p", "HEAD"] if _has_head(top) else []
    commit = _git(top, "commit-tree", tree, *parents, "-m", f"CarlEgid snapshot before the commands of a turn {label}"[:200])
    if commit.returncode != 0:
        raise RuntimeError(commit.stderr.strip()[:300] or "git commit-tree failed")
    sha = commit.stdout.strip()
    updated = _git(top, "update-ref", ref, sha)
    if updated.returncode != 0:
        raise RuntimeError(updated.stderr.strip()[:300] or "git update-ref failed")
    snapshot = {"ref": ref, "commit": sha, "tree": tree, "top": str(top), "pathspec": pathspec, "root": str(root),
                "turn": str(turn), "label": label[:120], "created_at": utc_now_iso()}
    if token:
        snapshot["token"] = str(token)
    return snapshot


# --------------------------------------------------------------------------- #
# File snapshot of projects without git (bounded)
# --------------------------------------------------------------------------- #

class TooLarge(Exception):
    """The project is beyond the caps of a file snapshot."""


def _ignored_dirs() -> set[str]:
    from engine.coding.workspace.paths import IGNORED_DIRS
    return set(IGNORED_DIRS)


def _scan(root: Path, exclude: set[Path] = frozenset(), max_files: int | None = None,
          max_bytes: int | None = None) -> dict[str, Any]:
    """
    Regular files (relative path -> size, mode), symbolic links (path -> target) and folders of the project, without
    the ignored folders (at any depth) and the excluded ones. Raises TooLarge as soon as a cap is passed.
    """
    ignored = _ignored_dirs()
    files: dict[str, dict[str, int]] = {}
    links: dict[str, str] = {}
    dirs: list[str] = []
    total = 0
    for current, dirnames, filenames in foreign_dirs.walk(root):
        here = Path(current)
        kept = []
        for name in dirnames:
            full = here / name
            if name in ignored:
                continue
            relative = full.relative_to(root).as_posix()
            if full.is_symlink():
                links[relative] = os.readlink(full)               # never followed
                continue
            if exclude and full.resolve() in exclude:
                continue
            kept.append(name)
            dirs.append(relative)
        dirnames[:] = sorted(kept)
        for name in filenames:
            full = here / name
            relative = full.relative_to(root).as_posix()
            try:
                info = full.lstat()
            except OSError:
                continue
            if stat.S_ISLNK(info.st_mode):
                links[relative] = os.readlink(full)
            elif stat.S_ISREG(info.st_mode):                      # sockets, pipes, devices: never copied
                files[relative] = {"size": info.st_size, "mode": stat.S_IMODE(info.st_mode)}
                total += info.st_size
            else:
                continue
            if max_files is not None and len(files) + len(links) > max_files:
                raise TooLarge(f"more than {max_files} files")
            if max_bytes is not None and total > max_bytes:
                raise TooLarge(f"larger than {max_bytes / (1024 * 1024):g} MB")
    return {"files": files, "links": links, "dirs": dirs, "bytes": total}


def _same_bytes(first: Path, second: Path) -> bool:
    try:
        if first.stat().st_size != second.stat().st_size:
            return False
        with first.open("rb") as a, second.open("rb") as b:
            while True:
                chunk = a.read(COMPARE_CHUNK)
                if chunk != b.read(COMPARE_CHUNK):
                    return False
                if not chunk:
                    return True
    except OSError:
        return False


def _caps(context: "ToolContext | None") -> tuple[float, int]:
    agent = getattr(getattr(getattr(context, "services", None), "settings", None), "agent", None)
    max_mb = getattr(agent, "command_snapshot_max_mb", DEFAULT_MAX_MB)
    max_files = getattr(agent, "command_snapshot_max_files", DEFAULT_MAX_FILES)
    return float(max_mb if max_mb is not None else DEFAULT_MAX_MB), int(max_files if max_files is not None else DEFAULT_MAX_FILES)


def take_file_snapshot(root: Path, folder: Path, conversation_id: str, turn: str, label: str = "",
                       max_mb: float = DEFAULT_MAX_MB, max_files: int = DEFAULT_MAX_FILES) -> dict[str, Any] | None:
    """
    Copies the project's files into `folder` (one per chat and turn) when the project is within the caps.
    Returns the snapshot, None when this turn already has one, {"skipped": True, "note": ...} beyond the caps.
    """
    root = Path(root).resolve()
    folder = Path(folder)
    if folder.exists():
        return None                                              # this turn already has its snapshot
    if max_mb <= 0 or max_files <= 0:
        return {"skipped": True, "note": "[no undo for commands: file snapshots are turned off]"}
    exclude = {folder.parent.parent.parent.resolve()}            # data/checkpoints itself, if it is inside the project
    try:
        scan = _scan(root, exclude, max_files=max_files, max_bytes=int(max_mb * 1024 * 1024))
    except TooLarge as exc:
        return {"skipped": True, "note": f"[no undo for commands: project {exc}]"}
    partial = folder.with_name(folder.name + ".partial")
    shutil.rmtree(partial, ignore_errors=True)
    copied: dict[str, dict[str, int]] = {}
    try:
        partial.mkdir(parents=True, exist_ok=True)               # a project with no files still gets its manifest
        for relative, info in scan["files"].items():
            target = partial / "files" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copyfile(root / relative, target, follow_symlinks=False)
            except OSError as exc:                                 # unreadable or vanished: not part of the snapshot
                logger.debug("Not copied in the command snapshot: %s (%s)", relative, exc)
                continue
            copied[relative] = info
        manifest = {"root": str(root), "files": copied, "links": scan["links"], "dirs": scan["dirs"]}
        (partial / FILE_SNAPSHOT_MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
        partial.rename(folder)                                   # complete or absent: never half a snapshot
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    return {"kind": FILE_SNAPSHOT_KIND, "ref": f"files/{_safe(conversation_id)}/{folder.name}", "dir": str(folder),
            "root": str(root), "turn": str(turn), "label": label[:120], "created_at": utc_now_iso(),
            "files": len(copied), "bytes": sum(info["size"] for info in copied.values())}


def _manifest(snapshot: dict) -> dict[str, Any]:
    return json.loads((Path(snapshot["dir"]) / FILE_SNAPSHOT_MANIFEST).read_text(encoding="utf-8"))


def _file_differences(snapshot: dict) -> list[tuple[str, str]]:
    manifest = _manifest(snapshot)
    root, saved = Path(snapshot["root"]), Path(snapshot["dir"]) / "files"
    current = _scan(root, {Path(snapshot["dir"]).parent.parent.parent.resolve()})
    rows: list[tuple[str, str]] = []
    for relative in manifest["files"]:
        if relative not in current["files"]:
            rows.append(("D", relative))
        elif not _same_bytes(saved / relative, root / relative):
            rows.append(("M", relative))
    for relative, target in manifest["links"].items():
        if relative not in current["links"]:
            rows.append(("D", relative))
        elif current["links"][relative] != target:
            rows.append(("M", relative))
    before = set(manifest["files"]) | set(manifest["links"])
    rows += [("A", relative) for relative in (set(current["files"]) | set(current["links"])) - before]
    return sorted(rows, key=lambda row: (row[1], row[0]))


def _remove_path(target: Path) -> None:
    if target.is_symlink() or target.is_file():
        remove_file(target)
    elif target.is_dir():
        note_removed(target)
        shutil.rmtree(target)


def _file_restore(snapshot: dict, rows: list[tuple[str, str]]) -> list[str]:
    manifest = _manifest(snapshot)
    root, saved = Path(snapshot["root"]), Path(snapshot["dir"]) / "files"
    restored: list[str] = []
    for status, relative in rows:
        target = root / relative
        try:
            if status == "A":
                if target.is_symlink() or target.is_file():
                    remove_file(target)
                restored.append(str(target))
                continue
            if relative in manifest["links"]:
                if target.is_symlink() or target.exists():
                    _remove_path(target)
                target.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(manifest["links"][relative], target)
            else:
                if target.is_symlink() or target.is_dir():
                    _remove_path(target)
                target.parent.mkdir(parents=True, exist_ok=True)
                # Copied next to it, then swapped in: also works for read-only files, never leaves half a file
                temporary = target.with_name(f".{target.name}.carlegid-restore")
                shutil.copyfile(saved / relative, temporary)
                os.chmod(temporary, manifest["files"][relative].get("mode", 0o644))
                os.replace(temporary, target)
            restored.append(str(target))
        except OSError as exc:
            logger.warning("File not restored from the command snapshot: %s (%s)", target, exc)
    # Folders the commands deleted come back (also empty ones); folders they created and left empty go away
    for relative in manifest["dirs"]:
        try:
            (root / relative).mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    known = set(manifest["dirs"])
    current_dirs = _scan(root, {Path(snapshot["dir"]).parent.parent.parent.resolve()})["dirs"]
    for relative in sorted((d for d in current_dirs if d not in known), key=lambda d: d.count("/"), reverse=True):
        try:
            (root / relative).rmdir()                             # only when empty
        except OSError:
            pass
    return restored


def _drop_file_snapshot(snapshot: dict) -> None:
    folder = snapshot.get("dir")
    if folder:
        shutil.rmtree(folder, ignore_errors=True)


def _record(store, conversation_id: str, snapshot: dict) -> None:
    """Adds the snapshot to the chat's list; frees what goes beyond the limits (git refs, old file copies)."""
    if store is None or not hasattr(store, "record_snapshot"):
        return
    dropped = store.record_snapshot(conversation_id, snapshot)
    for old in dropped:                                          # snapshots beyond the limit
        if old.get("kind") == FILE_SNAPSHOT_KIND:
            _drop_file_snapshot(old)
            continue
        drop_ignored_copy(old.get("ignored"))
        try:
            _git(Path(old["top"]), "update-ref", "-d", old["ref"])
        except (OSError, subprocess.SubprocessError, KeyError):
            pass
    if snapshot.get("kind") == FILE_SNAPSHOT_KIND and hasattr(store, "snapshots"):
        file_snapshots = [item for item in store.snapshots(conversation_id) if item.get("kind") == FILE_SNAPSHOT_KIND]
        for old in file_snapshots[MAX_FILE_SNAPSHOTS_PER_CHAT:]:  # most recent first: keep the last N copies
            _drop_file_snapshot(old)
            if hasattr(store, "forget_snapshot"):
                store.forget_snapshot(conversation_id, old["ref"])


def snapshot_before_commands(context: "ToolContext") -> dict[str, Any] | None:
    """
    Before the first command of a turn: git projects get the git snapshot (as before); other projects a bounded file
    snapshot. Recorded with the restore points. {"skipped": True, "note": ...} when the project is beyond the caps.
    """
    root = getattr(context, "project_root", None)
    if root is None:
        return None
    store = getattr(context.services, "checkpoints", None)
    turn = store.turn_number(context.conversation_id) if store is not None and hasattr(store, "turn_number") else None
    turn_label = str(turn or utc_now_iso())
    # The token tells apart turns that share a restore-point number (turns without edits): one snapshot per turn
    token = store.turn_token(context.conversation_id) if store is not None and hasattr(store, "turn_token") else ""
    repo = repo_of(Path(root))
    if repo is not None:
        snapshot = take_snapshot(Path(root), context.conversation_id, turn_label, repo=repo, token=token)
        if snapshot and store is not None and hasattr(store, "chat_folder"):
            _add_ignored_copy(snapshot, repo, store.chat_folder(context.conversation_id) / FILE_SNAPSHOT_FOLDER
                              / _safe(f"{turn_label}-{token}{IGNORED_SUFFIX}" if token else f"{turn_label}{IGNORED_SUFFIX}"),
                              context)
    elif store is not None and hasattr(store, "chat_folder") and Path(root).is_dir():
        max_mb, max_files = _caps(context)
        folder = store.chat_folder(context.conversation_id) / FILE_SNAPSHOT_FOLDER / _safe(
            f"{turn_label}-{token}" if token else turn_label)
        snapshot = take_file_snapshot(Path(root), folder, context.conversation_id, turn_label,
                                      max_mb=max_mb, max_files=max_files)
        if snapshot and snapshot.get("skipped"):
            return snapshot
    else:
        return None
    if snapshot:
        _record(store, context.conversation_id, snapshot)
    return snapshot


def _add_ignored_copy(snapshot: dict, repo: tuple[Path, str], folder: Path, context) -> None:
    """The ignored files of a git project beside its snapshot (a failure leaves the git snapshot as it is)."""
    max_mb, max_files = _caps(context)
    try:
        copy = take_ignored_copy(_git, repo[0], repo[1], folder, _ignored_dirs(), min(max_mb, IGNORED_MAX_MB),
                                 min(max_files, IGNORED_MAX_FILES))
    except Exception as exc:
        logger.info("Ignored files not copied with the command snapshot: %s", exc)
        return
    if copy and copy.get("skipped"):
        logger.info("Ignored files not copied with the command snapshot: %s", copy["skipped"])
    elif copy:
        snapshot["ignored"] = copy


def differences(snapshot: dict) -> list[tuple[str, str]]:
    """(status, path) of what differs now from the snapshot: M changed, D deleted since, A created since."""
    if snapshot.get("kind") == FILE_SNAPSHOT_KIND:
        return _file_differences(snapshot)
    top = Path(snapshot["top"])
    current = _worktree_tree(top, snapshot.get("pathspec") or ".")
    # -z: a path with a quote, a backslash or a tab comes as it is, never C-quoted (quotepath=off still quotes those)
    done = _git(top, "diff", "--name-status", "-z", "--no-renames", snapshot["tree"], current,
                "--", snapshot.get("pathspec") or ".")
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip()[:300] or "git diff failed")
    fields = done.stdout.split("\0")
    rows = ignored_differences(snapshot.get("ignored"), top)
    saved = {path for _, path in rows}
    rows += [(status[:1], path) for status, path in zip(fields[0::2], fields[1::2])
             if status and path and path not in saved]
    return sorted(rows, key=lambda row: (row[1], row[0]))


def turn_snapshot(store, conversation_id: str) -> dict[str, Any] | None:
    """The snapshot taken before the commands of the current turn (None: none taken, or not known)."""
    if store is None or not hasattr(store, "snapshots") or not hasattr(store, "turn_token"):
        return None
    token = store.turn_token(conversation_id)
    return next((item for item in store.snapshots(conversation_id)
                 if token and (item.get("token") == token or str(item.get("ref", "")).endswith(f"-{token}"))), None)


def originals(snapshot: dict, root: Path, paths: list[str]) -> dict[str, str | None]:
    """The text of the project files (relative to root) in the snapshot: None = not there; unreadable ones left out."""
    found: dict[str, str | None] = {}
    if snapshot.get("kind") == FILE_SNAPSHOT_KIND:
        saved, known = Path(snapshot["dir"]) / "files", _manifest(snapshot)["files"]
        for path in paths:
            try:
                found[path] = (saved / path).read_text(encoding="utf-8") if path in known else None
            except (OSError, UnicodeDecodeError):
                continue
        return found
    top = Path(snapshot["top"])
    prefix = Path(root).resolve().relative_to(top)
    names = {path: (prefix / path).as_posix() for path in paths}
    listed = _git(top, "ls-tree", "-r", "-z", "--name-only", "--full-tree", snapshot["commit"], "--",
                  *(f":(literal){name}" for name in names.values()))
    if listed.returncode != 0:
        return found
    present = set(listed.stdout.split("\0"))
    for path, name in names.items():
        if name not in present:
            found[path] = None
            continue
        try:
            shown = _git(top, "cat-file", "blob", f"{snapshot['commit']}:{name}")
        except UnicodeDecodeError:
            continue
        if shown.returncode == 0:
            found[path] = shown.stdout
    return found


def preview(snapshot: dict, rows: list[tuple[str, str]]) -> dict:
    """Preview for the confirmation dialog (same shape as the destructive guard's)."""
    from engine.core.i18n import localization_fields, msg

    labels = {"M": "changed", "D": "deleted", "A": "created", "T": "changed"}
    title = msg("Restore the project as it was before the commands of this turn: {count} files differ", count=len(rows))
    warning = msg("The changes made since then by the commands AND by any other means to these files are lost; "
                  "files created since then are deleted.")
    lines = [f"{labels.get(status, status)}: {path}" for status, path in rows[:MAX_PREVIEW_LINES]]
    return {"severity": "full", "items": [{"title": str(title), **localization_fields(title), "lines": lines,
                                           "count": len(rows), "command": snapshot.get("ref", "")}],
            "warning": warning, **localization_fields(warning, "warning_")}


def restore(snapshot: dict, rows: list[tuple[str, str]] | None = None) -> list[str]:
    """Puts the files back as in the snapshot (the user's index is not touched). Returns the paths restored."""
    rows = differences(snapshot) if rows is None else rows
    if snapshot.get("kind") == FILE_SNAPSHOT_KIND:
        return _file_restore(snapshot, rows)
    top = Path(snapshot["top"])
    ignored = saved_paths(snapshot.get("ignored"))
    kept = [path for _, path in rows if path in ignored]
    rows_git = [(status, path) for status, path in rows if path not in ignored]
    back = [path for status, path in rows_git if status != "A"]
    created = [path for status, path in rows_git if status == "A"]
    if back:
        handle, index_file = tempfile.mkstemp(prefix="carlegid-index-")
        os.close(handle)
        os.unlink(index_file)
        try:
            read = _git(top, "read-tree", snapshot["tree"], index_file=index_file)
            if read.returncode != 0:
                raise RuntimeError(read.stderr.strip()[:300] or "git read-tree failed")
            for start in range(0, len(back), 200):
                done = _git(top, "checkout-index", "-f", "--", *back[start:start + 200], index_file=index_file)
                if done.returncode != 0:
                    raise RuntimeError(done.stderr.strip()[:300] or "git checkout-index failed")
        finally:
            Path(index_file).unlink(missing_ok=True)
    for path in created:
        target = (top / path)
        try:
            if target.is_file() or target.is_symlink():
                remove_file(target)
        except OSError as exc:
            logger.warning("File created after the snapshot not removed: %s (%s)", target, exc)
    if kept:
        ignored_restore(snapshot["ignored"], top, kept)
    return [str(top / path) for _, path in rows]
