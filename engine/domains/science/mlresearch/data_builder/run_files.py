"""
The files of the data builder, under <training_root>/data_builder/ (owner-only):

  recipes/<name>.yaml        the owner's recipes (store.py)
  runs/<run>/recipe.json     the run's recipe as it was confirmed (the canonical form: what the run makes)
  runs/<run>/state.json      status, counts, the live estimate, the dataset folder at the end
  runs/<run>/journal.jsonl   one line per row IN INDEX ORDER (kept or dropped, its values, its example): streamed,
                             the resume point is the line after the last complete one
  runs/<run>/records.jsonl   the kept examples handed to the importer at the end (output.py)
  runs/<run>/scratch/        the sandboxed checks' request files
  queue.json                 the runs waiting (training/run_queue.py's file and functions, this folder's own queue)
  block_cache.sqlite3        the block cache (cache.py)
"""

from __future__ import annotations

import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any, Iterator

FOLDER, RECIPES, RUNS = "data_builder", "recipes", "runs"
RECIPE, STATE, JOURNAL, SCRATCH = "recipe.json", "state.json", "journal.jsonl", "scratch"
QUEUED, RUNNING, WAITING, STOPPED, FINISHED, FAILED, BUDGET, INTERRUPTED = (
    "queued", "running", "waiting", "stopped", "finished", "failed", "budget", "interrupted")
LIVE = (QUEUED, RUNNING, WAITING)
RESUMABLE = (STOPPED, FAILED, INTERRUPTED)
FLUSH_ROWS, FLUSH_S = 32, 1.0


def root(settings: Any) -> Path:
    from engine.domains.science.mlresearch.training.run_record import training_root

    return training_root(settings) / FOLDER


def runs_root(settings: Any) -> Path:
    return root(settings) / RUNS


def owner_only(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def write_json(path: Path, value: dict) -> None:
    """Written to a temporary file, then renamed over the old one (a reader never sees half of it)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    owner_only(temporary)
    os.replace(temporary, path)


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


# --------------------------------------------------------------------------- #
# Runs
# --------------------------------------------------------------------------- #

def new_run(runs: Path, name: str) -> Path:
    slug = re.sub(r"[^\w.-]+", "_", name or "recipe").strip("._")[:40] or "recipe"
    folder = runs / f"{slug}-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
    folder.mkdir(parents=True)
    return folder


def run_folder(runs: Path, run_id: str) -> Path | None:
    """The run's folder (None: no such run, or a name that is not a plain folder name)."""
    if not re.fullmatch(r"[\w.-]{1,120}", run_id or "") or run_id.startswith("."):
        return None
    folder = runs / run_id
    return folder if (folder / STATE).is_file() else None


def all_runs(runs: Path) -> list[Path]:
    """Every run folder, newest first."""
    if not runs.is_dir():
        return []
    found = [f for f in runs.iterdir() if f.is_dir() and (f / STATE).is_file()]
    return sorted(found, key=lambda f: (f / STATE).stat().st_mtime, reverse=True)


# --------------------------------------------------------------------------- #
# The journal
# --------------------------------------------------------------------------- #

def journal_rows(folder: Path) -> Iterator[dict]:
    """The journal's complete lines (a line cut by a crash is not one)."""
    path = folder / JOURNAL
    if not path.is_file():
        return
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.endswith("\n"):
                return
            yield json.loads(line)


def repair_journal(folder: Path) -> int:
    """Cuts a last line a crash left half-written; returns the index of the next row to make."""
    path = folder / JOURNAL
    if not path.is_file():
        return 0
    good, next_row = 0, 0
    with path.open("rb") as handle:
        for line in handle:
            if not line.endswith(b"\n"):
                break
            try:
                next_row = int(json.loads(line)["i"]) + 1
            except (ValueError, KeyError):
                break
            good += len(line)
    if good != path.stat().st_size:
        with path.open("r+b") as handle:
            handle.truncate(good)
    return next_row


class JournalWriter:
    """Appends rows; flushed every FLUSH_ROWS rows or FLUSH_S seconds (a crash loses at most that: the block cache
    makes them again cheaply)."""

    def __init__(self, folder: Path) -> None:
        path = folder / JOURNAL
        self.handle = path.open("a", encoding="utf-8")
        owner_only(path)
        self.unflushed, self.flushed_at = 0, time.monotonic()

    def write(self, row: dict) -> None:
        self.handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        self.unflushed += 1
        if self.unflushed >= FLUSH_ROWS or time.monotonic() - self.flushed_at >= FLUSH_S:
            self.flush()

    def flush(self) -> None:
        self.handle.flush()
        self.unflushed, self.flushed_at = 0, time.monotonic()

    def close(self) -> None:
        self.flush()
        self.handle.close()
