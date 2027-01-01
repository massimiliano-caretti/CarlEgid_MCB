"""
The journal of a desktop session (DESK-02): every step that would act is written down, flushed and synced BEFORE its
input is sent, with an idempotency key, so a crash or a kill can never make CarlEgid send it again.

  idempotency_key()   one step of one session: sha256 of (session, step index, kind, canonical arguments)
  Journal             <dir>/<session id>.jsonl, append only (folder 700, file 600): session_start, intent (before
                      the input), done / failed (after it), cancelled_not_run, session_end. A key already written is
                      never executed again, whatever its status
  recover()           at the first claim of a desktop, for every journal of that desktop: each step with an intent and no outcome gets "cancelled, not run"
                      (dispatch_started says whether its input may have begun) and its session an end. It only
                      writes: nothing is ever re-run. A journal seen finished (ended, every intent with its outcome)
                      and unchanged since (same size and time) is not read again in this process (_FINISHED): a chat's
                      session resumed turn after turn stays cheap to reopen

What is written: kinds, target labels, sizes and digests; never typed text, never a screen.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

TERMINAL = ("done", "failed", "cancelled_not_run", "refused")
SUFFIX = ".jsonl"
_FINISHED: dict[str, tuple[int, int]] = {}         # journal path -> (size, mtime) when it was last seen finished


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        found = path.stat()
    except OSError:
        return None
    return found.st_size, found.st_mtime_ns


def idempotency_key(session_id: str, index: int, kind: str, arguments: dict) -> str:
    canonical = json.dumps({"session": session_id, "step": index, "kind": kind, "arguments": arguments},
                           sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def digest(arguments: dict) -> str:
    """What the journal keeps of a step's arguments: a digest, never the text typed."""
    return hashlib.sha256(json.dumps(arguments, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def _private_folder(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(folder, 0o700)
    except OSError:
        pass
    return folder


# --------------------------------------------------------------------------- #
# One session's journal
# --------------------------------------------------------------------------- #

class Journal:
    def __init__(self, folder: Path, session_id: str):
        self.path = _private_folder(Path(folder)) / f"{session_id}{SUFFIX}"
        self.session_id = session_id
        self.status: dict[str, str] = {}
        if self.path.exists():
            for record in read(self.path):
                if record.get("key"):
                    self.status[record["key"]] = record["status"]

    def write(self, status: str, _sync: bool = True, **fields) -> dict:
        """_sync False only for a record whose loss changes nothing (a claim released or resumed between turns)."""
        record = {"t": round(time.time(), 3), "session": self.session_id, "status": status, **fields}
        new = not self.path.exists()
        with self.path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
            out.flush()
            if _sync:
                os.fsync(out.fileno())                    # on disk before any input is sent
        if new:
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        if fields.get("key"):
            self.status[fields["key"]] = status
        if status == "session_end" and "intent" not in self.status.values():
            _FINISHED[str(self.path)] = _stamp(self.path)     # nothing left for recover() to mark
        return record

    def known(self, key: str) -> str | None:
        return self.status.get(key)

    def intent(self, key: str, index: int, kind: str, summary: str, arguments: dict) -> None:
        if key in self.status:
            raise ValueError(f"step {key} is already in the journal ({self.status[key]}): never sent twice")
        self.write("intent", key=key, step=index, kind=kind, summary=summary[:200], digest=digest(arguments),
                   dispatch_started=True)

    def outcome(self, key: str, status: str, detail: str = "") -> None:
        if status not in TERMINAL:
            raise ValueError(f"unknown outcome {status}")
        self.write(status, key=key, detail=detail[:300])


def read(path: Path) -> list[dict]:
    records = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            records.append(json.loads(line))
        except ValueError:                                # a line cut by a crash mid-write: ignored, never replayed
            continue
    return records


# --------------------------------------------------------------------------- #
# Recovery at start
# --------------------------------------------------------------------------- #

def pending(path: Path, records: list[dict] | None = None) -> list[dict]:
    """The intents of a journal that have no outcome (records: the journal already read)."""
    last: dict[str, dict] = {}
    for record in read(path) if records is None else records:
        if record.get("key"):
            last[record["key"]] = record
    return [record for record in last.values() if record["status"] == "intent"]


def recover(folder: Path, desktop: str | None = None) -> list[dict]:
    """Marks every unfinished step of every journal (of this desktop only, when given: call it while holding that
    desktop's claim, so no live session's journal is touched) "cancelled, not run" and ends its session; returns those
    steps. Nothing is executed: a restart never replays an input."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    marked = []
    for path in sorted(folder.glob(f"*{SUFFIX}")):
        if _FINISHED.get(str(path)) == _stamp(path):
            continue                                      # finished and unchanged since: nothing to mark
        records = read(path)
        start = next((record for record in records if record.get("status") == "session_start"), {})
        if desktop is not None and start.get("desktop") not in (None, desktop):
            continue
        open_session = bool(records) and records[-1].get("status") != "session_end"
        steps = pending(path, records)                    # one read per journal
        if not steps and not open_session:
            _FINISHED[str(path)] = _stamp(path)
            continue
        journal = Journal(folder, path.stem)
        for step in steps:
            journal.outcome(step["key"], "cancelled_not_run", "the session was interrupted (restart): not run again; "
                            "its input may have begun" if step.get("dispatch_started") else "not run")
            marked.append({**step, "status": "cancelled_not_run"})
        journal.write("session_end", reason="recovered after an interruption")
    return marked
