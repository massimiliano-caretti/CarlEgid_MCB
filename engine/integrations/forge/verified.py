"""
What a commit may contain: the verified state of the files and the stray files left out (F115).

  stray_files()        untracked files that look generated or left behind (logs, caches, editor backups, merge
                       leftovers): git_commit_plan proposes them in no commit and git_commit add_all leaves them out
  verification_point() the moment the code was last verified: the last passing test run of the current turn after
                       CarlEgid's last edit (start of the run), else the end of the latest turn whose delivery report
                       says the tests passed after the last change
  changed_after()      the files to commit modified after that moment (modification time; a deleted file by its
                       folder's): changed by the user, a script or an editor after the tests ran
  commit_check()       integrations.forge.verified_commits: "off" (default, nothing checked), "warn" (the commit goes
                       on and its result names what is not verified), "require" (refused until the tests run again)

The check is by modification time, not content: a file touched without a change counts as changed (the safe side).
"""

from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from engine.core.service_views import ConversationStorage

MODES = ("off", "warn", "require")
# Untracked files that are never meant for a commit unless named on purpose
STRAY_NAMES = ("*.log", "*.tmp", "*.temp", "*.bak", "*.swp", "*.swo", "*~", "*.orig", "*.rej", "*.pyc", "*.pyo",
               ".DS_Store", "Thumbs.db", "desktop.ini", ".coverage", ".coverage.*", "nohup.out", "core", "core.[0-9]*")
STRAY_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".nox", "node_modules",
              ".ipynb_checkpoints", ".hypothesis", "htmlcov", ".idea", ".vscode"}


def is_stray(path: str) -> bool:
    parts = Path(path).parts
    return any(part in STRAY_DIRS for part in parts[:-1]) or any(fnmatch.fnmatch(parts[-1], p) for p in STRAY_NAMES)


def stray_files(changes) -> list[str]:
    """The untracked (status "?") stray files among workflow.changed_files()."""
    return [c.path for c in changes if c.status == "?" and is_stray(c.path)]


@dataclass
class VerifiedPoint:
    status: str          # passed | failed | stale | not_run
    since: float = 0.0   # epoch seconds: a file modified later is not covered by the verification
    source: str = ""


def _iso_seconds(text: str) -> float:
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0.0


def verification_point(context) -> VerifiedPoint:
    try:
        from engine.coding.verification.loop_hooks import session_for
        log = getattr(session_for(context), "evidence", None)
    except Exception:
        log = None
    if log is not None:
        runs = [r for r in log.runs("test") if not r.cached and r.source != "baseline" and not r.timed_out
                and not r.no_tests]
        if runs:
            fresh = [r for r in log.fresh_runs("test") if r.recorded_at]
            if not fresh or fresh[-1] is not runs[-1]:
                return VerifiedPoint("stale", source="current turn")
            last = fresh[-1]
            return VerifiedPoint("passed" if last.ok else "failed", last.recorded_at - last.duration_s, "current turn")
    from engine.integrations.forge.workflow import tests_evidence

    tests = tests_evidence(context)
    if tests["status"] in ("passed", "failed") and tests.get("source", "").startswith("turn of"):
        return VerifiedPoint(tests["status"], _latest_report_time(context), tests["source"])
    return VerifiedPoint(tests["status"] if tests["status"] != "passed" else "not_run", source=tests.get("source", ""))


def chat_messages(context) -> list:
    """The messages of the tool's chat ([] when they cannot be read): the one read of the conversation store here."""
    try:
        services: ConversationStorage = context.services
        return services.conversations.list_messages(context.conversation_id) or []
    except Exception:
        return []


def _latest_report_time(context) -> float:
    for message in reversed(chat_messages(context)):
        if any(isinstance(c, dict) and c.get("kind") == "delivery_report" for c in message.get("attachments") or []):
            return _iso_seconds(message.get("created_at") or "")
    return 0.0


def changed_after(repo: Path, files: list[str], since: float) -> list[str]:
    later = []
    for name in files:
        path = Path(repo) / name
        target = path if os.path.lexists(path) else path.parent
        try:
            if target.stat().st_mtime > since:
                later.append(name)
        except OSError:
            continue
    return later


def commit_check(context, repo: Path, files: list[str], mode: str) -> tuple[str, str]:
    """(refusal, note) for the files a commit will contain; ("", "") when the mode is off or all is verified."""
    mode = mode if mode in MODES else "off"
    if mode == "off" or not files:
        return "", ""
    point = verification_point(context)
    if point.status == "passed":
        later = changed_after(repo, files, point.since)
        problem = (f"changed after the last passing test run ({point.source}): " + ", ".join(later[:10])) if later else ""
    elif point.status == "failed":
        problem = f"the last test run failed ({point.source})"
    elif point.status == "stale":
        problem = f"the code changed after the last test run ({point.source})"
    else:
        problem = "no recorded test run covers these changes"
    if not problem:
        return "", ""
    if mode == "require":
        return ("COMMIT REFUSED (integrations.forge.verified_commits=require): " + problem +
                ". Run the tests again (run_tests) and commit what they checked; nothing was committed."), ""
    return "", "NOT VERIFIED: " + problem + ". Say so to the user."
