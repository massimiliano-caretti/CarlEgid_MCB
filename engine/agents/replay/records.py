"""
The files of the replays and of the regression suite (SG-4), user-owned, under the app's data folder:

  <data_dir>/replay/<user>/runs/<replay id>.json      one replay: its source, policy, permission notes, the two
                                                      snapshots and the comparison (the newest MAX_RUNS kept)
  <data_dir>/replay/<user>/cases.jsonl                the conquered cases (suite.py), one JSON object per line
  <data_dir>/replay/<user>/results.jsonl              one line per case run by a suite run (appended, never rewritten)
  <data_dir>/replay/<user>/suite/<suite run id>.json  a suite run: its progress and its report

<user> is the account id ("guest" without an account): a user only ever reads his own folder. Every file is plain
JSON written atomically; a line that cannot be read is skipped (a newer version's line is never lost: it stays).
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from engine.core.atomic_write import atomic_write
from engine.core.ids import is_valid_id

logger = logging.getLogger(__name__)

FOLDER = "replay"
MAX_RUNS = 200                    # replay records kept per user (the oldest go first)
MAX_SUITE_RUNS = 50
_UNSAFE = re.compile(r"[^A-Za-z0-9_-]")


def user_key(user_id: str | None) -> str:
    return _UNSAFE.sub("_", user_id)[:80] if user_id else "guest"


# --------------------------------------------------------------------------- #
# JSON and JSON Lines
# --------------------------------------------------------------------------- #

def read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=1, default=str))


def read_lines(path: Path) -> list[dict[str, Any]]:
    """The objects of a JSON Lines file; an unreadable line is skipped (and kept in the file)."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    items = []
    for line in text.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            items.append(item)
    return items


def append_line(path: Path, item: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(item, ensure_ascii=False, default=str) + "\n")


def rewrite_lines(path: Path, keep) -> int:
    """Rewrites the file with the lines `keep(item)` accepts (unreadable lines kept as they were); the lines dropped."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    kept, dropped = [], 0
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            kept.append(line)
            continue
        if isinstance(item, dict) and not keep(item):
            dropped += 1
        else:
            kept.append(line)
    if dropped:
        atomic_write(path, "".join(f"{line}\n" for line in kept))
    return dropped


# --------------------------------------------------------------------------- #
# One user's folder
# --------------------------------------------------------------------------- #

class ReplayFiles:
    """The replay folder of one user (module docstring)."""

    def __init__(self, data_dir: Path | str, user_id: str | None):
        self.user_id = user_id
        self.folder = Path(data_dir) / FOLDER / user_key(user_id)
        self.runs_dir = self.folder / "runs"
        self.suite_dir = self.folder / "suite"
        self.cases_file = self.folder / "cases.jsonl"
        self.results_file = self.folder / "results.jsonl"

    def run_path(self, replay_id: str) -> Path | None:
        return self.runs_dir / f"{replay_id}.json" if is_valid_id(replay_id) else None

    def write_run(self, record: dict[str, Any]) -> None:
        path = self.run_path(record["id"])
        if path is None:
            raise ValueError(f"invalid replay id {record['id']!r}")
        write_json(path, record)
        self._prune(self.runs_dir, MAX_RUNS)

    def read_run(self, replay_id: str) -> dict[str, Any] | None:
        path = self.run_path(replay_id)
        record = read_json(path) if path is not None else None
        return record if record and record.get("user_id") == self.user_id else None

    def suite_path(self, run_id: str) -> Path | None:
        return self.suite_dir / f"{run_id}.json" if is_valid_id(run_id) else None

    def write_suite(self, state: dict[str, Any]) -> None:
        path = self.suite_path(state["id"])
        if path is None:
            raise ValueError(f"invalid suite run id {state['id']!r}")
        write_json(path, state)
        self._prune(self.suite_dir, MAX_SUITE_RUNS)

    def read_suite(self, run_id: str) -> dict[str, Any] | None:
        path = self.suite_path(run_id)
        state = read_json(path) if path is not None else None
        return state if state and state.get("user_id") == self.user_id else None

    @staticmethod
    def _prune(folder: Path, keep: int) -> None:
        try:
            files = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime)
        except OSError:
            return
        for path in files[:-keep] if len(files) > keep else []:
            try:
                path.unlink()
            except OSError as exc:
                logger.debug("Old replay record not removed: %s", exc)
