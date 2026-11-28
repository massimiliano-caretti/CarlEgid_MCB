"""
Row fields and hygiene of the coding benchmark (scripts/bench/run_coding_bench.py), coding review 2026-10-12 (R4 fix 9):

  enable_trace        every bench turn is traced (run trace mode "always"), v1 included: a false "done" of a task is
                      explainable afterwards from its trace
  stop_reason         why the turn ended, in every task row: read_timeout (the engine never answered the client),
                      budget_stop (the benchmark stopped the turn at its time budget), else the run's own status
                      (finished, step_limit, stuck, strategy_stop, question, error)
  unanswered_grade    the grade of a turn the engine never answered: the hidden tests are not run and the row says
                      check_not_run (an infrastructure failure, never a coding failure of the model)
  stray_files         throwaway files an agent leaves in the graded copy (test_current.js, *_backup.py, *.backup,
                      *.bak, *.orig, *.original): listed in the task record ("stray_files"); remove_stray_files
                      deletes them right before the hidden tests run, from the benchmark's OWN working copy only
                      (owned=True: the copy the bench made for the task), never from a user folder (--check-only and
                      --compare-tool folders are only listed)
  EMPTY_NUMBERS       the run numbers of a row before anything is known
"""

from __future__ import annotations

import fnmatch
import os
from pathlib import Path

import httpx

EMPTY_NUMBERS = {"prompt_tokens": None, "eval_tokens": None, "model_seconds": None, "fix_rounds": None, "findings": None,
                 "stop_status": None, "run_id": None, "trace_files": 0, "resolved_model": None, "claimed_done": None,
                 "claims": None, "invalid_calls": None, "recovery_attempts": None, "recovered_calls": None,
                 "new_warnings_on_changed_lines": None, "blueprint": None}
STRAY_PATTERNS = ("test_current.js", "*_backup.py", "*_backup.js", "*.backup", "*.bak", "*.orig", "*.original")
SKIPPED_DIRS = {".git", "node_modules", "__pycache__", "_hidden", ".venv", "venv", ".pytest_cache", "build", "dist",
                "target", ".carlegid"}
READ_TIMEOUT, BUDGET_STOP = "read_timeout", "budget_stop"
UNANSWERED_OUTPUT = "NOT RUN: the engine did not answer (ReadTimeout); the hidden tests were not run"


def enable_trace(client: httpx.Client, base: str, conversation_id: str) -> None:
    """Trace mode "always" for the chat of a bench turn (never fails the task when the engine refuses)."""
    try:
        client.put(f"{base}/api/runs/{conversation_id}/trace", json={"mode": "always"})
    except httpx.HTTPError:
        pass


def quiet(client: httpx.Client, base: str, on: bool, label: str = "bench", ttl_s: float = 1800) -> dict | None:
    """Quiet benchmark mode (B1, engine/llm/residency/quiet.py): on (renewed before every turn: it ends by itself
    ttl_s after the last renewal if the bench dies) or off; the engine's state, recorded in the run (None: an engine
    without the mode, or not reachable)."""
    post = getattr(client, "post", None)              # a test's fake client may only read
    if post is None:
        return None
    try:
        answer = post(f"{base}/api/bench/quiet", json={"on": on, "label": label, "ttl_s": ttl_s})
        return answer.json() if answer.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None


def delete_conversation(client: httpx.Client, base: str, conversation_id: str) -> None:
    try:
        client.delete(f"{base}/api/conversations/{conversation_id}")
    except httpx.HTTPError:
        pass


def stop_reason(stats: dict, numbers: dict | None = None) -> str:
    """Why the turn ended (see the module docstring); stats are the stream stats, numbers the run data."""
    if stats.get("read_timeout"):
        return READ_TIMEOUT
    if stats.get("timed_out"):
        return BUDGET_STOP
    status = (numbers or {}).get("stop_status")
    if status:
        return str(status)
    return "error" if stats.get("errors") else "unknown"


def failed_row_fields(exc: BaseException) -> dict:
    """The fields of a row whose task raised before it could be graded: a client timeout is not a coding failure."""
    unanswered = isinstance(exc, httpx.TimeoutException)
    return {"check_not_run": unanswered, "stop_reason": READ_TIMEOUT if unanswered else "error"}


def unanswered_grade(constraints: dict) -> dict:
    """The grade of a turn the engine never answered: nothing run, nothing proved, check_not_run."""
    return {"passed": False, "not_run": True, "target_ok": False, "regression_ok": True, "target_failures": 0,
            "regressions": 0, "output": UNANSWERED_OUTPUT, "constraints": constraints}


def stray_files(work_dir: Path) -> list[str]:
    """Relative paths of the throwaway files left in a working copy (STRAY_PATTERNS), sorted."""
    found = []
    for folder, dirs, files in os.walk(work_dir):
        dirs[:] = [d for d in dirs if d not in SKIPPED_DIRS]
        for name in files:
            if any(fnmatch.fnmatch(name, pattern) for pattern in STRAY_PATTERNS):
                found.append((Path(folder) / name).relative_to(work_dir).as_posix())
    return sorted(found)


def remove_stray_files(work_dir: Path, owned: bool) -> list[str]:
    """
    The stray files of the copy, removed only when `owned` (the benchmark made this copy for the task). A folder the
    user prepared or another tool left is never touched: the files are only listed.
    """
    found = stray_files(work_dir)
    if owned:
        for relative in found:
            try:
                (work_dir / relative).unlink()
            except OSError:
                pass
    return found


def row_notes(result: dict) -> str:
    """What the console line adds for the new fields: the stop reason (when not a plain finish) and the stray files."""
    text = ""
    reason = result.get("stop_reason")
    if reason and reason != "finished":
        text += f", stop: {reason}"
    if result.get("stray_files"):
        text += f", {len(result['stray_files'])} stray file(s) removed before the check"
    return text
