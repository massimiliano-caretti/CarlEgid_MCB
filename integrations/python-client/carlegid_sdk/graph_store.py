"""
The checkpoints of graph runs (carlegid_sdk.graph): one JSON file per run, written atomically after every step.

    <folder>/<run_id>.json    the run (below); <folder>/<run_id>.lock  held while a process runs it
    <folder>/.key             the store's own key (random, created once): every checkpoint carries an HMAC-SHA256 of
                              its content made with it, so a file changed by hand, by another program or copied from
                              another store is refused, never resumed from

Private: the folder is created 0700 and the files 0600 (the state may hold what the steps read).
Default folder: ~/.carlegid/graph_runs (CARLEGID_GRAPH_RUNS overrides it); a graph may name its own.

A checkpoint (format FORMAT, version FORMAT_VERSION):
    format, version, sdk           what wrote it
    graph, graph_digest            the graph's name and the digest of its structure: a run is resumed only by the same
                                   graph (same nodes, edges, pauses and state schema)
    run_id, seq                    seq = the steps committed so far
    status                         running | interrupted | done | rejected | failed
    state                          the state after the last committed step
    next                           the node that runs next ("__end__": nothing left)
    in_flight                      {node, step, attempt, started_at} while a step runs: after a crash the step is the
                                   uncommitted one (it runs again, attempt + 1), never a committed one
    interrupt                      the pause waiting for a decision {node, when, question, editable}, else None
    cleared                        {node, step}: the pause before that step was approved (no second question after a
                                   crash between the approval and the step)
    conversation_id                the run's CarlEgid chat (created at its first CarlEgid step or pause)
    history                        one entry per committed step and per decision (bounded: the last MAX_HISTORY)
    error                          why the run failed (failed only)
    saved_at, mac

Compatibility: a field may be added within a format version (readers ignore the fields they do not know: the previous
SDK still reads the file). An incompatible change raises FORMAT_VERSION and adds a step to MIGRATIONS (version ->
function of the data): an older checkpoint is migrated in memory when it is read, step by step, the same way every
time (idempotent), and written in the new format only at the run's next step. A checkpoint of a newer format than
this SDK knows is refused with a message (update carlegid-sdk), never guessed at.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import time
from pathlib import Path
from typing import Callable, Iterator

from carlegid_sdk.version import __version__

FORMAT = "carlegid-graph-checkpoint"
FORMAT_VERSION = 1
MIGRATIONS: dict[int, Callable[[dict], dict]] = {}       # version N -> the data in version N + 1 (none yet)
KEY_FILE = ".key"
KEY_BYTES = 32
RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
MAX_HISTORY = 500
RUNNING, INTERRUPTED, DONE, REJECTED, FAILED = "running", "interrupted", "done", "rejected", "failed"
STATUSES = (RUNNING, INTERRUPTED, DONE, REJECTED, FAILED)
ENV_FOLDER = "CARLEGID_GRAPH_RUNS"


class CheckpointError(Exception):
    """A checkpoint that cannot be used: missing, changed outside the SDK, of another graph or of an unknown format."""


def default_folder() -> Path:
    return Path(os.environ.get(ENV_FOLDER) or Path.home() / ".carlegid" / "graph_runs").expanduser()


def check_run_id(run_id: str) -> str:
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise CheckpointError(f"run_id {run_id!r}: letters, digits, '.', '_' and '-' only, at most 64 characters")
    return run_id


def canonical(data: dict) -> bytes:
    """The bytes the MAC covers: the checkpoint without its mac, keys sorted, no spaces."""
    content = {key: value for key, value in data.items() if key != "mac"}
    return json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


# --------------------------------------------------------------------------- #
# The store
# --------------------------------------------------------------------------- #

class CheckpointStore:
    """Checkpoints of one folder (see the module docstring)."""

    def __init__(self, folder: str | os.PathLike | None = None):
        self.folder = Path(folder).expanduser() if folder else default_folder()

    # -- the key ------------------------------------------------------------

    def _key(self, create: bool) -> bytes:
        path = self.folder / KEY_FILE
        try:
            return bytes.fromhex(path.read_text(encoding="ascii").strip())
        except FileNotFoundError:
            if not create:
                raise CheckpointError(f"{path}: the store's key is missing, so no checkpoint of {self.folder} can "
                                      "be verified") from None
        except (OSError, ValueError) as exc:
            raise CheckpointError(f"{path}: the store's key cannot be read ({exc})") from exc
        self._private_folder()
        key = secrets.token_bytes(KEY_BYTES)
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:                            # another process created it first: use that one
            return self._key(create=False)
        with os.fdopen(descriptor, "w", encoding="ascii") as stream:
            stream.write(key.hex())
        return key

    def _private_folder(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            os.chmod(self.folder, 0o700)

    def mac(self, data: dict, create: bool = False) -> str:
        return hmac.new(self._key(create), canonical(data), hashlib.sha256).hexdigest()

    # -- runs ---------------------------------------------------------------

    def path(self, run_id: str) -> Path:
        return self.folder / f"{check_run_id(run_id)}.json"

    def exists(self, run_id: str) -> bool:
        return self.path(run_id).is_file()

    def save(self, data: dict) -> None:
        """Writes the checkpoint atomically (a crash leaves the previous one or this one, never half of either)."""
        data = {**data, "format": FORMAT, "version": FORMAT_VERSION, "sdk": __version__, "saved_at": time.time()}
        if len(data.get("history") or []) > MAX_HISTORY:
            data["history"] = data["history"][-MAX_HISTORY:]
        data["mac"] = self.mac(data, create=True)
        target = self.path(data["run_id"])
        self._private_folder()
        descriptor, temporary = tempfile.mkstemp(dir=self.folder, prefix=".checkpoint-", suffix=".tmp")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, target)
            temporary = ""
            _sync_folder(self.folder)
        finally:
            if temporary:
                Path(temporary).unlink(missing_ok=True)

    def load(self, run_id: str) -> dict:
        """The checkpoint, verified and migrated to FORMAT_VERSION (CheckpointError when it cannot be used)."""
        path = self.path(run_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise CheckpointError(f"no checkpoint of run {run_id} in {self.folder}") from None
        except (OSError, ValueError) as exc:
            raise CheckpointError(f"{path.name}: not a readable checkpoint ({exc})") from exc
        if not isinstance(data, dict) or data.get("format") != FORMAT:
            raise CheckpointError(f"{path.name}: not a graph checkpoint")
        version = data.get("version")
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise CheckpointError(f"{path.name}: unknown checkpoint version {version!r}")
        if version > FORMAT_VERSION:
            raise CheckpointError(f"{path.name}: written by a newer carlegid-sdk ({data.get('sdk')}, checkpoint "
                                  f"format {version}; this one reads up to {FORMAT_VERSION}): update carlegid-sdk")
        if not isinstance(data.get("mac"), str) or not hmac.compare_digest(data["mac"], self.mac(data)):
            raise CheckpointError(f"{path.name}: the checkpoint was changed outside carlegid-sdk (its MAC does not "
                                  "match): it is not resumed")
        if data.get("run_id") != run_id:
            raise CheckpointError(f"{path.name}: it belongs to run {data.get('run_id')!r}")
        data = migrate(data)
        if data.get("status") not in STATUSES or not isinstance(data.get("state"), dict):
            raise CheckpointError(f"{path.name}: incomplete checkpoint (status or state)")
        return data

    def runs(self) -> list[dict]:
        """The runs of the folder, newest first: {run_id, graph, status, seq, saved_at} (unreadable files skipped)."""
        rows = []
        for path in self.folder.glob("*.json") if self.folder.is_dir() else []:
            try:
                data = self.load(path.stem)
            except CheckpointError:
                continue
            rows.append({key: data.get(key) for key in ("run_id", "graph", "status", "seq", "saved_at")})
        return sorted(rows, key=lambda row: row.get("saved_at") or 0, reverse=True)

    def delete(self, run_id: str) -> bool:
        try:
            self.path(run_id).unlink()
            return True
        except FileNotFoundError:
            return False

    @contextlib.contextmanager
    def lock(self, run_id: str) -> Iterator[None]:
        """One process at a time per run (released by the system when the process dies: a crash leaves no lock)."""
        self._private_folder()
        path = self.folder / f"{check_run_id(run_id)}.lock"
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            if not _try_lock(descriptor):
                raise CheckpointError(f"run {run_id} is already running in another process")
            try:
                yield
            finally:
                _unlock(descriptor)
        finally:
            os.close(descriptor)


# --------------------------------------------------------------------------- #
# Migrations and file system helpers
# --------------------------------------------------------------------------- #

def migrate(data: dict) -> dict:
    """The data in FORMAT_VERSION: each step of MIGRATIONS from its version on (nothing to do in the current one)."""
    version = data["version"]
    while version < FORMAT_VERSION:
        step = MIGRATIONS.get(version)
        if step is None:
            raise CheckpointError(f"checkpoint format {version}: no migration to {version + 1}")
        data = {**step(dict(data)), "version": version + 1}
        version += 1
    return data


def _sync_folder(folder: Path) -> None:
    """The rename itself survives a power cut (POSIX; a no-op where folders cannot be opened)."""
    if os.name != "posix":
        return
    with contextlib.suppress(OSError):
        descriptor = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _try_lock(descriptor: int) -> bool:
    try:
        import fcntl
    except ImportError:                                    # Windows
        import msvcrt
        try:
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(descriptor: int) -> None:
    with contextlib.suppress(OSError, ImportError):
        try:
            import fcntl
        except ImportError:
            import msvcrt
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            return
        fcntl.flock(descriptor, fcntl.LOCK_UN)
