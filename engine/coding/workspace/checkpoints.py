"""
Restore points for file changes.

At every user message a restore point is opened (in memory only: its folder
is created the first time the turn changes a file, so turns without edits
cost no disk writes). The first time a turn changes a file (edit_file,
multi_edit, write_file) its original version is saved in
data/checkpoints/<chat>/<number>/ as its exact BYTES (encoding and line endings untouched: an undo
gives back the very same file; the text views below decode it only for diffs). This makes it possible to go
back one or more turns ("undo the changes"), and the agent can try new
approaches without ruining the project.
Every restore appends the undone points to data/checkpoints/<chat>/reverts.json (scripts/training/export_trajectories.py
never exports a reverted turn as a successful trajectory).

Changes made by scripts and commands (run_python, run_shell...) are not recorded file by file: in a project
that is a git repository the whole working tree is snapshotted before the first command of the turn
(engine/coding/workspace/command_snapshot.py, refs/carlegid/<chat>/<turn>); the snapshots are listed in
data/checkpoints/<chat>/snapshots.json and offered by undo_changes. Projects without git get a bounded copy of their
files instead (data/checkpoints/<chat>/commands/<turn>/, only under agent.command_snapshot_max_mb / _max_files).

Best observed state of a turn (BestStateTracker): after every test / command run the bytes of the files the turn
changed are kept in memory with the outcome (failing tests, errors). When the strategy reset fires
(engine/agents/strategy/attempts.py) the working tree branches from the BEST state observed for the failing command (fewest
failures, then most passing tests, then the latest) instead of keeping a broken state or starting from scratch;
files the turn had not changed yet at that moment go back to their original from the restore point of the turn.
"""

from __future__ import annotations

import json
import logging
import shutil
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any


if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

MANIFEST = "manifest.json"
SNAPSHOTS = "snapshots.json"
REVERTS = "reverts.json"                 # restore points undone by the user (number, created_at, reverted_at)
MAX_REVERTS_PER_CHAT = 200
MAX_CHECKPOINTS_PER_CHAT = 30
MAX_SNAPSHOTS_PER_CHAT = 10


class CheckpointStore:
    def __init__(self, root: Path):
        self._root = root
        # Restore points opened but not written yet: {chat: (number, label, created_at)}
        self._pending: dict[str, tuple[int, str, str]] = {}
        # Random token of the turn opened last per chat (turns without edits share their restore point's number)
        self._turn_tokens: dict[str, str] = {}
        self._lock = threading.RLock()
        # Called with (chat, undone points) after every restore (engine/agents/runs/trajectory_labels.py on_reverted)
        self.revert_observers: list = []

    def _chat_dir(self, conversation_id: str) -> Path:
        from engine.storage.temporary_chat import chat_folder
        return chat_folder(self._root, conversation_id, "checkpoints")   # a temporary chat's: TEMPORARY_CHAT

    def _numbers(self, conversation_id: str) -> list[int]:
        folder = self._chat_dir(conversation_id)
        return sorted(int(p.name) for p in folder.iterdir() if p.name.isdigit()) if folder.exists() else []

    def _manifest(self, folder: Path) -> dict[str, Any]:
        try:
            return json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"label": "", "created_at": "", "files": {}}

    def begin(self, conversation_id: str, label: str) -> int:
        """
        New restore point at the start of a turn. Nothing is written yet: the folder is created (and the oldest
        points beyond the limit deleted) by the first save_original. Returns the number the point will have.
        """
        with self._lock:
            pending = self._pending.get(conversation_id)
            numbers = self._numbers(conversation_id)
            last = max(numbers[-1] if numbers else 0, pending[0] - 1 if pending else 0)
            number = last + 1
            self._turn_tokens[conversation_id] = uuid.uuid4().hex[:10]
            self._pending[conversation_id] = (number, label[:120], datetime.now().isoformat(timespec="seconds"))
            return number

    def _create(self, conversation_id: str, number: int, label: str, created_at: str) -> Path:
        numbers = self._numbers(conversation_id)
        folder = self._chat_dir(conversation_id) / str(number)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / MANIFEST).write_text(json.dumps({"label": label, "created_at": created_at, "files": {}}), encoding="utf-8")
        for old in numbers[:max(0, len(numbers) + 1 - MAX_CHECKPOINTS_PER_CHAT)]:
            shutil.rmtree(self._chat_dir(conversation_id) / str(old), ignore_errors=True)
        return folder

    def _current_folder(self, conversation_id: str) -> Path:
        """Folder of the current restore point, created now if the turn had not changed anything yet."""
        pending = self._pending.pop(conversation_id, None)
        if pending:
            return self._create(conversation_id, *pending)
        numbers = self._numbers(conversation_id)
        if not numbers:
            return self._create(conversation_id, 1, "changes", datetime.now().isoformat(timespec="seconds"))
        return self._chat_dir(conversation_id) / str(numbers[-1])

    def save_original(self, conversation_id: str, path: Path, original: bytes | str | None) -> None:
        """
        Saves the original version of the file (None = the file did not exist) only once per restore point.
        Pass the original BYTES: text is accepted for old callers, but then the file still on disk is copied when it
        exists (it has not been written yet), so the restore gives back the exact bytes.
        """
        if isinstance(original, str):
            try:
                original = Path(path).read_bytes()
            except OSError:
                original = original.encode("utf-8")
        with self._lock:
            self._save_original(conversation_id, path, original)

    def _save_original(self, conversation_id: str, path: Path, original: bytes | None) -> None:
        folder = self._current_folder(conversation_id)
        manifest = self._manifest(folder)
        key = str(path.resolve())
        if key in manifest["files"]:
            return
        copy_name = None
        if original is not None:
            copy_name = f"{len(manifest['files']):04d}_{path.name}"
            (folder / copy_name).write_bytes(original)
        manifest["files"][key] = copy_name
        (folder / MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")

    def list(self, conversation_id: str) -> list[dict[str, Any]]:
        """Restore points with changed files, most recent first."""
        result = []
        for number in reversed(self._numbers(conversation_id)):
            manifest = self._manifest(self._chat_dir(conversation_id) / str(number))
            if manifest["files"]:
                result.append({"id": number, "label": manifest["label"], "created_at": manifest["created_at"],
                               "files": sorted(manifest["files"])})
        return result

    def turn_changes(self, conversation_id: str) -> list[tuple[Path, str | None]]:
        """Files changed in the current turn with their original version (None = new file)."""
        if conversation_id in self._pending:
            return []                                      # the current turn has not changed anything yet
        numbers = self._numbers(conversation_id)
        if not numbers:
            return []
        folder = self._chat_dir(conversation_id) / str(numbers[-1])
        changes = []
        for file_path, copy_name in self._manifest(folder)["files"].items():
            changes.append((Path(file_path), _copy_text(folder / copy_name) if copy_name else None))
        return changes

    def turn_original(self, conversation_id: str, path: Path) -> tuple[bool, bytes | None]:
        """
        Original bytes of a file changed in the current turn: (known, bytes); bytes None = the file did not exist.
        known False when the turn's restore point does not record the file.
        """
        with self._lock:
            if conversation_id in self._pending:
                return False, None
            numbers = self._numbers(conversation_id)
            return self.original_of(conversation_id, numbers[-1], path) if numbers else (False, None)

    def original_of(self, conversation_id: str, checkpoint_id: int | None, path: Path) -> tuple[bool, bytes | None]:
        """turn_original for one restore point of the chat, by its number."""
        if checkpoint_id is None:
            return False, None
        with self._lock:
            folder = self._chat_dir(conversation_id) / str(int(checkpoint_id))
            files = self._manifest(folder)["files"]
            key = str(Path(path).resolve())
            if key not in files:
                return False, None
            if files[key] is None:
                return True, None
            try:
                return True, (folder / files[key]).read_bytes()
            except OSError:
                return False, None

    def point_files(self, conversation_id: str, checkpoint_id: int) -> list[tuple[Path, str | None]] | None:
        """
        Files of one restore point with their EXACT original text (newlines untouched; None = the file was new).
        None when the point does not exist. Used by the editor review (per-hunk accept/reject in VS Code).
        """
        folder = self._chat_dir(conversation_id) / str(int(checkpoint_id))
        if not (folder / MANIFEST).is_file():
            return None
        files = []
        for file_path, copy_name in self._manifest(folder)["files"].items():
            original = None
            if copy_name:
                from engine.core.atomic_write import decode_text
                data = (folder / copy_name).read_bytes()
                original = data.decode(decode_text(data)[1].encoding)     # line endings untouched
            files.append((Path(file_path), original))
        return files

    def restore_targets(self, conversation_id: str, checkpoint_id: int) -> list[tuple[int, Path, bool]]:
        """What restore() would touch: (point number, file, True = the file would be deleted)."""
        result = []
        for number in [n for n in self._numbers(conversation_id) if n >= checkpoint_id]:
            for file_path, copy_name in self._manifest(self._chat_dir(conversation_id) / str(number))["files"].items():
                result.append((number, Path(file_path), copy_name is None))
        return result

    def restore(self, conversation_id: str, checkpoint_id: int, remove=None) -> list[str]:
        """
        Brings the files back to the state BEFORE the given point, undoing the following turns too.
        Returns the restored files; the undone points are deleted. remove(path): how a file created in an undone turn
        goes away (the deletion guard keeps it in the trash); default: unlinked.
        """
        from engine.core.atomic_write import note_written, remove_file
        with self._lock:                                   # no save_original / begin of the chat in between
            restored: list[str] = []
            undone: list[dict[str, Any]] = []
            for number in reversed([n for n in self._numbers(conversation_id) if n >= checkpoint_id]):
                folder = self._chat_dir(conversation_id) / str(number)
                manifest = self._manifest(folder)
                undone.append({"number": number, "created_at": manifest.get("created_at", ""),
                               "reverted_at": datetime.now().isoformat(timespec="seconds")})
                for file_path, copy_name in manifest["files"].items():
                    target = Path(file_path)
                    if copy_name is None:
                        if remove is not None and target.exists():
                            remove(target)                             # the file had been created in that turn
                        else:
                            remove_file(target)
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(folder / copy_name, target)
                        note_written(target.resolve(), target.stat().st_size == 0)
                    if file_path not in restored:
                        restored.append(file_path)
                shutil.rmtree(folder, ignore_errors=True)
            self._record_reverts(conversation_id, undone)
        for observer in list(self.revert_observers):       # e.g. trajectory labels / model x task table (outside the lock)
            try:
                observer(conversation_id, undone)
            except Exception as exc:
                logger.debug("Revert observer failed: %s", exc)
        return restored

    def _record_reverts(self, conversation_id: str, undone: list[dict[str, Any]]) -> None:
        """Undone restore points (REVERTS): a reverted turn is never exported as a successful trajectory."""
        if not undone:
            return
        path = self._chat_dir(conversation_id) / REVERTS
        with self._lock:                                   # read-modify-write of the chat's REVERTS file
            try:
                items = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
                items = (items if isinstance(items, list) else []) + undone
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(items[-MAX_REVERTS_PER_CHAT:]), encoding="utf-8")
            except (OSError, ValueError):
                pass

    def reverts(self, conversation_id: str) -> list[dict[str, Any]]:
        try:
            items = json.loads((self._chat_dir(conversation_id) / REVERTS).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []

    def turn_number(self, conversation_id: str) -> int | None:
        """Number of the restore point of the current turn (opened by begin), None when none was opened."""
        with self._lock:
            pending = self._pending.get(conversation_id)
            if pending:
                return pending[0]
            numbers = self._numbers(conversation_id)
            return numbers[-1] if numbers else None

    def snapshots(self, conversation_id: str) -> list[dict[str, Any]]:
        """Snapshots taken before the commands of a turn (command_snapshot.py), most recent first."""
        try:
            items = json.loads((self._chat_dir(conversation_id) / SNAPSHOTS).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [item for item in reversed(items) if isinstance(item, dict) and item.get("ref")]

    def record_snapshot(self, conversation_id: str, snapshot: dict[str, Any]) -> list[dict[str, Any]]:
        """Adds a snapshot to the chat's list; returns the ones dropped beyond the limit (their refs go too)."""
        with self._lock:
            items = list(reversed(self.snapshots(conversation_id))) + [snapshot]
            dropped, items = items[:-MAX_SNAPSHOTS_PER_CHAT], items[-MAX_SNAPSHOTS_PER_CHAT:]
            folder = self._chat_dir(conversation_id)
            folder.mkdir(parents=True, exist_ok=True)
            (folder / SNAPSHOTS).write_text(json.dumps(items), encoding="utf-8")
            return dropped

    def turn_token(self, conversation_id: str) -> str:
        """Token of the current turn of the chat ("" when no turn was opened in this process)."""
        with self._lock:
            return self._turn_tokens.get(conversation_id, "")

    def chat_folder(self, conversation_id: str) -> Path:
        """Folder of the chat's restore points (command_snapshot.py keeps its file snapshots in it)."""
        return self._chat_dir(conversation_id)

    def forget_snapshot(self, conversation_id: str, ref: str) -> None:
        with self._lock:
            items = [item for item in reversed(self.snapshots(conversation_id)) if item.get("ref") != ref]
            path = self._chat_dir(conversation_id) / SNAPSHOTS
            if path.parent.exists():
                path.write_text(json.dumps(items), encoding="utf-8")

    def delete_conversation(self, conversation_id: str) -> None:
        self._pending.pop(conversation_id, None)
        self._turn_tokens.pop(conversation_id, None)
        shutil.rmtree(self._chat_dir(conversation_id), ignore_errors=True)


def _copy_text(copy: Path) -> str:
    """Text of a saved original for diffs: decoded like the editing tools do ("\n" line endings, any encoding)."""
    from engine.core.atomic_write import decode_text
    try:
        return decode_text(copy.read_bytes())[0]
    except OSError:
        return ""


def record_before_change(context: "ToolContext", path: Path, original: bytes | str | None) -> None:
    """
    Called by the tools before writing a file (original = its current bytes, None = it does not exist yet).
    Also the last line of defence of CarlEgid's own folders: raises ProtectedPathError (engine/coding/workspace/protected_paths.py)
    for a write the agent may never do, whatever tool forgot to check it.
    """
    from engine.coding.workspace.protected_paths import ensure_writable
    ensure_writable(path, context)
    store = getattr(context.services, "checkpoints", None)
    if store is not None:
        store.save_original(context.conversation_id, path, original)


# --------------------------------------------------------------------------- #
# Best observed state of the turn (branch from it at a strategy reset)
# --------------------------------------------------------------------------- #

MAX_STATE_BYTES = 4_000_000            # files of one observed state kept in memory at most (beyond: not restorable)
BEST_STATE_NOTE = (
    "[Restored the best state of this turn] The files were put back to how they were when `{command}` had {failures} "
    "failing (the latest run had {latest}): {files}. The edits made after that point were discarded; apply the step "
    "back above starting from this state, and re-read these files before editing them.")


@dataclass
class ObservedState:
    key: str                            # command that measured the state (attempts.py key: tool + target)
    failures: int                       # failing tests + errors (or 1 for a failing command, 0 when it passed)
    passed: int | None                  # passing tests when known
    order: int                          # measurement number in the turn (later is better on ties)
    label: str = ""                     # what the note shows (the command)
    files: dict[str, bytes | None] | None = field(default=None, repr=False)   # absolute path -> bytes (None = absent)

    @property
    def measured(self) -> bool:
        """The run gave a result: test counts, or a command that passed (a failure without counts may be a timeout)."""
        return self.passed is not None or self.failures == 0

    def test_files(self) -> dict[str, bytes | None]:
        """The turn's own test files at that moment: two states are compared only when these are the same."""
        from engine.coding.verification.impact import is_test_file
        return {key: data for key, data in (self.files or {}).items() if is_test_file(Path(key).name)}

    def same_measure(self, other: "ObservedState") -> bool:
        return (self.files is not None and other.files is not None and self.test_files() == other.test_files()
                and (self.passed is None) == (other.passed is None))

    def beats(self, other: "ObservedState") -> bool:
        """
        Strictly better under the same tests: more tests pass and no fewer were run. The bare number of failures says
        nothing: a broken import is ONE error with no test run, a new test still red is one failure more.
        """
        if not self.same_measure(other):
            return False
        if self.passed is None or other.passed is None:
            return self.failures < other.failures
        return self.passed > other.passed and self.passed + self.failures >= other.passed + other.failures


def snapshot_paths(paths, max_bytes: int = MAX_STATE_BYTES) -> dict[str, bytes | None] | None:
    """Current bytes of the files (None for a missing one); None when they are larger than max_bytes together."""
    snapshot: dict[str, bytes | None] = {}
    total = 0
    for path in paths:
        key = str(Path(path).resolve())
        try:
            data = Path(key).read_bytes() if Path(key).is_file() else None
        except OSError:
            return None
        total += len(data or b"")
        if total > max_bytes:
            return None
        snapshot[key] = data
    return snapshot


class BestStateTracker:
    """Outcomes of the commands of a turn with the files changed at that moment; the best one per command."""

    def __init__(self, max_bytes: int = MAX_STATE_BYTES):
        self._max_bytes = max_bytes
        self._best: dict[str, ObservedState] = {}
        self._latest: dict[str, ObservedState] = {}
        self._order = 0
        self.restores = 0

    def record(self, key: str, failures: int, passed: int | None, paths, label: str = "") -> ObservedState:
        self._order += 1
        state = ObservedState(key, int(failures), passed, self._order, label or key,
                              snapshot_paths(paths, self._max_bytes))
        self._latest[key] = state
        best = self._best.get(key)
        # the latest wins ties and starts a new measure when the tests changed; a run without a result measures nothing
        if state.files is not None and (best is None or (state.measured and not best.beats(state))):
            self._best[key] = state
        return state

    def best(self, key: str) -> ObservedState | None:
        return self._best.get(key)

    def latest(self, key: str) -> ObservedState | None:
        return self._latest.get(key)

    def candidate(self, key: str) -> ObservedState | None:
        """The best state when it is strictly better than the latest measurement of the same command (beats)."""
        best, latest = self._best.get(key), self._latest.get(key)
        if best is None or latest is None or best is latest or not best.beats(latest):
            return None
        return best

    def restored(self, state: ObservedState) -> None:
        """The working tree is back at `state`: it is also the latest measurement of its command now."""
        self._latest[state.key] = state
        self.restores += 1


def restore_plan(state: ObservedState, current_paths, original_of) -> list[tuple[Path, bytes | None]] | None:
    """
    What to write to bring the files back to `state`: [(path, bytes or None = delete)], only files that differ.
    original_of(path) -> (known, bytes | None): the original of a file the turn changed after the state was measured.
    None when an original is unknown (a partial restore would leave an inconsistent tree).
    """
    files = state.files or {}
    plan: list[tuple[Path, bytes | None]] = []
    for key in sorted(set(files) | {str(Path(p).resolve()) for p in current_paths}):
        if key in files:
            wanted = files[key]
        else:
            known, wanted = original_of(Path(key))
            if not known:
                return None
        path = Path(key)
        try:
            now = path.read_bytes() if path.is_file() else None
        except OSError:
            return None
        if now != wanted:
            plan.append((path, wanted))
    return plan
