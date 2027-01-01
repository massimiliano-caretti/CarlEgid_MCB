"""
PC-7.5: the time to the FIRST valid patch of a run (scripts/bench/team_vs_single.py). The bench grades once, at the
end, so a run's wall time is only an upper bound of when a valid patch existed. Here candidate checkpoints are
registered DURING the run and verified in order AFTER it, by the same hidden checks as the run (a fresh copy of the
task with the candidate's files written over it, graded by coding_bench_grading.grade_any): the first one that passes
is the time to the first valid patch. When none passes, a passed run keeps its end-of-run time, the bound it was.

  Checkpoints        a run's candidates: (seconds since the run started, {path: bytes | None = deleted}, source),
                     at most MAX_CHECKPOINTS (the later ones are counted, not kept: the end of the run is graded anyway)
  Watcher            a thread registering the working copy as a candidate whenever its files change (the arms that
                     edit the folder in place: single, delegated); it arms itself once the copy equals a fresh copy of
                     the task, so a copy still being made is never a candidate
  arena_files(...)   the project arm's candidate: the changes the done tasks kept in the project's Arena record
                     (<data>/arenas/<id>.json, attempt <seq> = task <seq>), combined in plan order
  first_valid(...)   the candidates graded in order; the first that passes (row fields)
  grade_files(...)   one candidate graded on a fresh copy of the task, removed after
"""

from __future__ import annotations

import json
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

MAX_CHECKPOINTS = 6
EVERY_S = 15.0                      # how often the working copy is looked at, once armed
ARMING_S = 1.0                      # how often before it is armed (the copy just made)


@dataclass
class Candidate:
    seconds: float
    files: dict[str, bytes | None] = field(default_factory=dict)
    source: str = ""                # "folder", or the project's tasks it holds


class Checkpoints:
    """The candidates of one run, in the order they were seen (thread safe)."""

    def __init__(self, limit: int = MAX_CHECKPOINTS):
        self.items: list[Candidate] = []
        self.limit, self.dropped = limit, 0
        self._lock = threading.Lock()

    def add(self, seconds: float, files: dict[str, bytes | None], source: str = "") -> bool:
        with self._lock:
            if not files or (self.items and self.items[-1].files == files):
                return False
            if len(self.items) >= self.limit:
                self.dropped += 1
                return False
            self.items.append(Candidate(round(float(seconds), 1), dict(files), source))
            return True


def changed_contents(root: Path, base: dict[str, str], now: dict[str, str]) -> dict[str, bytes | None]:
    """The files of `now` that differ from `base` with their bytes; None for a file gone."""
    changed: dict[str, bytes | None] = {path: None for path in base if path not in now}
    for path, digest in now.items():
        if base.get(path) != digest:
            try:
                changed[path] = (root / path).read_bytes()
            except OSError:
                continue
    return changed


class Watcher:
    """Registers the working copy as a candidate when its files change (see the module docstring); a context
    manager that runs a thread, or look() called by hand (tests)."""

    def __init__(self, work_dir: Path, pristine: dict[str, str], checkpoints: Checkpoints,
                 snapshot: Callable[[Path], dict[str, str]] | None = None, every_s: float = EVERY_S,
                 clock: Callable[[], float] = time.monotonic):
        if snapshot is None:
            from coding_bench_tasks import snapshot_files as snapshot
        self.work_dir, self.pristine, self.checkpoints = work_dir, pristine, checkpoints
        self.snapshot, self.every_s, self.clock = snapshot, every_s, clock
        self.started = clock()
        self.armed, self.last = False, pristine
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def look(self) -> None:
        if not self.work_dir.is_dir():
            return
        now = self.snapshot(self.work_dir)
        if not self.armed:
            self.armed = now == self.pristine
            return
        if now == self.last:
            return
        self.last = now
        self.checkpoints.add(self.clock() - self.started, changed_contents(self.work_dir, self.pristine, now),
                             "folder")

    def _loop(self) -> None:
        while not self._stop.wait(self.every_s if self.armed else ARMING_S):
            try:
                self.look()
            except OSError:                        # a file moved under it: the next look sees the new state
                continue

    def __enter__(self) -> "Watcher":
        self.started = self.clock()
        self._thread = threading.Thread(target=self._loop, name="team-checkpoints", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=30)


def arena_files(data_dir: Path | None, arena_id: str, seqs: list[int]) -> dict[str, bytes | None]:
    """The combined changes of the project's tasks `seqs` from its Arena record ({} when it cannot be read)."""
    if data_dir is None or not arena_id or "/" in arena_id or ".." in arena_id:
        return {}
    try:
        record = json.loads((Path(data_dir) / "arenas" / f"{arena_id}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    combined: dict[str, bytes | None] = {}
    wanted = {int(seq) for seq in seqs}
    for attempt in sorted(record.get("attempts") or [], key=lambda item: int(item.get("number") or 0)):
        if int(attempt.get("number") or 0) not in wanted:
            continue
        for change in attempt.get("changes") or []:
            after = change.get("after")
            combined[str(change.get("path"))] = None if after is None else str(after).encode("utf-8")
    return combined


def grade_files(task: Any, folder: Path, files: dict[str, bytes | None], options: Any = None) -> bool:
    """A candidate graded like the run: a fresh copy of the task in `folder` (removed after), its files written."""
    from coding_bench_grading import grade_any, prepare_task

    if folder.exists():
        shutil.rmtree(folder)
    try:
        before = prepare_task(task, folder, options)
        for name, data in files.items():
            relative = Path(name)
            if relative.is_absolute() or ".." in relative.parts:
                continue
            target = folder / relative
            if data is None:
                target.unlink(missing_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
        return bool(grade_any(task, folder, before, None, options, clean_stray=True).get("passed"))
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def first_valid(checkpoints: Checkpoints, grade: Callable[[Candidate], bool], end_s: float | None,
                passed: bool) -> dict:
    """The row fields: first_valid_s (the first candidate that passes, never later than the end of the run; else
    the end-of-run time of a passed run, else None), where it came from, and how many candidates were seen / tried."""
    tried = 0
    for candidate in checkpoints.items:
        tried += 1
        if grade(candidate):
            seconds = candidate.seconds if end_s is None else min(candidate.seconds, float(end_s))
            return {"first_valid_s": seconds, "first_valid_from": candidate.source,
                    "checkpoints": len(checkpoints.items) + checkpoints.dropped, "checkpoints_tried": tried}
    return {"first_valid_s": end_s if passed else None, "first_valid_from": "end of run" if passed else "",
            "checkpoints": len(checkpoints.items) + checkpoints.dropped, "checkpoints_tried": tried}


__all__ = ["Candidate", "Checkpoints", "MAX_CHECKPOINTS", "Watcher", "arena_files", "changed_contents", "first_valid",
           "grade_files"]
