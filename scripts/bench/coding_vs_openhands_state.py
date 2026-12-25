"""
The state of a coding_vs_openhands.py run (split out by size, and light enough for the trials' wrapper to import):
DIR/state.json, and whether a stopped run may be resumed.

A run is resumed (--run RUN --resume) only in its own folder, for the same plan, from the same clean commit, and only
when it was neither recorded nor a smoke run: the rows already measured (DIR/bench/results.jsonl, by label) then stay,
and each arm runs only the tasks it has no counted row for (a task not measured, disturbed on every try, runs again).
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

STATE = "state.json"
FINISHED = ("recorded", "smoke done")


class State:
    def __init__(self, path: Path, **fields):
        self.path, self.data = path, {"pid": os.getpid(), "started": datetime.now().isoformat(timespec="seconds"),
                                      **fields}

    def update(self, **fields) -> None:
        self.data.update(fields, updated=datetime.now().isoformat(timespec="seconds"))
        self.path.write_text(json.dumps(self.data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def read_state(root: Path) -> dict:
    """DIR/state.json ({} when missing or unreadable)."""
    try:
        found = json.loads((Path(root) / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def used_s(root: Path, state: dict) -> float:
    """Seconds a stopped run has used of its plan's own limit (stopping.max_minutes): `used_s` at its last started
    step, plus the time until the last task it finished. The task it was stopped in is not counted (at most one)."""
    used = float(state.get("used_s") or 0)
    try:
        last_row = (Path(root) / "bench" / "results.jsonl").stat().st_mtime
        return used + max(0.0, last_row - datetime.fromisoformat(state["updated"]).timestamp())
    except (OSError, KeyError, ValueError):
        return used


def resume_problem(state: dict, plan_id: str, run: str, commit: str) -> str:
    """'' when the run in `state` may be resumed as run `run` of plan `plan_id` at `commit`; else why not."""
    if not state:
        return "the folder holds no run to resume (no state.json)"
    if state.get("plan") != plan_id or state.get("run") != run:
        return f"the folder holds run {state.get('run')!r} of plan {state.get('plan')!r}, not {run!r} of {plan_id!r}"
    if state.get("smoke") or state.get("phase") in FINISHED:
        return f"that run is finished ({state.get('phase')}): nothing to resume"
    if not commit or commit.endswith("-dirty"):
        return f"this checkout's commit cannot be proved the same ({commit or 'unknown'}): run from a clean clone"
    if state.get("commit") != commit:
        return f"that run measured commit {state.get('commit') or 'unknown'}, this checkout is {commit}"
    return ""


def resumable_run(root: Path, plan_id: str, commit: str) -> str:
    """The run id DIR holds unfinished for `plan_id` at `commit` ('' = none): what the trials' wrapper resumes."""
    state = read_state(root)
    run = str(state.get("run") or "")
    return run if run and not resume_problem(state, plan_id, run, commit) else ""
