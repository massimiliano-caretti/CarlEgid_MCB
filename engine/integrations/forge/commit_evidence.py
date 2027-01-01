"""
PC-8.15: the evidence of a PR tied to the exact commit it proposes (integrations.forge.pr_evidence, default on: the
description says which commit the recorded tests cover and in which environment; nothing is ever claimed).

  evidence(context, repo, commit, base)   {"commit", "status", "detail", "files", "record_id", "environment"}:
      exact      the passing tests of an earlier turn ran on exactly the content of this commit: the environment
                 record of that green (engine/coding/verification/environment_record.py) holds HEAD and the blob of
                 every changed file, compared here with the commit's own blobs
      by_time    the passing run of the current turn, and no file of this commit (base..commit) modified after it
                 (verified.py: by modification time, the safe side)
      changed    files of this commit differ from what the passing tests ran on (named)
      failed     the last recorded run failed
      unknown    nothing ties the recorded tests to this commit
      not_run    no recorded test run
  markdown(found, ci_note)   the "## Evidence" section of the PR description / of the evidence comment
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.core.service_views import SettingsView
from engine.integrations.forge import verified, workflow

EXACT, BY_TIME, CHANGED, FAILED, UNKNOWN, NOT_RUN = "exact", "by_time", "changed", "failed", "unknown", "not_run"
MAX_FILES = 300
MAX_NAMED = 8


def _blob(repo: Path, rev: str, path: str) -> str | None:
    code, out = workflow.git(repo, "rev-parse", "--verify", "--quiet", f"{rev}:{path}")
    return out.strip() if code == 0 and out.strip() else None


def content_differences(repo: Path, content: dict, commit: str) -> list[str] | None:
    """The paths where the commit differs from the recorded content ([] = identical); None when it cannot be told."""
    head, files = content.get("head") or "", content.get("files") or {}
    if not head or content.get("truncated") or not commit:
        return None
    code, out = workflow.git(repo, "diff", "--name-only", "--no-renames", head, commit)
    if code != 0:
        return None
    paths = sorted({line for line in out.splitlines() if line.strip()} | set(files))
    if len(paths) > MAX_FILES:
        return None
    differences = []
    for path in paths:
        if verified.is_stray(path):
            continue                                   # logs, caches, editor backups: never meant for a commit
        expected = files[path] if path in files else _blob(repo, head, path)
        if expected != _blob(repo, commit, path):
            differences.append(path)
    return differences


def commit_files(repo: Path, base: str, commit: str) -> list[str]:
    code, out = workflow.git(repo, "diff", "--name-only", f"{base}...{commit}") if base else (1, "")
    return [line for line in out.splitlines() if line.strip()] if code == 0 else []


def _record(context: Any, repo: Path) -> dict | None:
    try:
        from engine.coding.verification.environment_record import latest_for
        view: SettingsView = context.services
        return latest_for(view.settings.paths.data_dir, repo)
    except Exception:
        return None


def evidence(context: Any, repo: Path, commit: str, base: str) -> dict[str, Any]:
    """What ties the recorded tests to `commit` (see the module docstring). Synchronous: call it in a thread."""
    from engine.coding.verification.environment_record import summary

    found: dict[str, Any] = {"commit": commit, "status": NOT_RUN, "detail": "", "files": [], "record_id": "",
                             "environment": ""}
    point = verified.verification_point(context)
    if point.source == "current turn":
        if point.status == "passed":
            later = verified.changed_after(repo, commit_files(repo, base, commit), point.since)
            found.update(status=CHANGED if later else BY_TIME, files=later[:MAX_NAMED])
        else:
            found["status"] = FAILED if point.status == "failed" else CHANGED
        return found
    tests = workflow.tests_evidence(context)
    record = _record(context, repo) if tests["status"] == "passed" else None
    if record is not None:
        found.update(record_id=str(record.get("id") or ""), environment=summary(record))
        differences = content_differences(repo, record.get("content") or {}, commit)
        if differences is not None:
            found.update(status=CHANGED if differences else EXACT, files=differences[:MAX_NAMED])
            return found
    found["status"] = {"passed": UNKNOWN, "failed": FAILED, "stale": CHANGED}.get(tests["status"], NOT_RUN)
    return found


def markdown(found: dict, ci_note: str = "") -> list[str]:
    commit = (found.get("commit") or "")[:12]
    files = ", ".join(found.get("files") or [])
    status = found.get("status")
    line = {
        EXACT: "- ✅ The recorded passing tests ran on exactly the content of this commit"
               + (f" (environment record `{found['record_id']}`)" if found.get("record_id") else "") + ".",
        BY_TIME: "- ✅ No file of this commit changed after the passing test run (by modification time).",
        CHANGED: "- ⚠️ This commit differs from what the passing tests ran on"
                 + (f": {files}" if files else "") + ".",
        FAILED: "- ❌ The last recorded test run failed.",
        UNKNOWN: "- ❔ The recorded tests cannot be tied to this commit.",
    }.get(status, "- Not run: CarlEgid recorded no test run for this commit.")
    lines = ["## Evidence", f"- Commit: `{commit or '?'}`", line]
    if found.get("environment"):
        lines.append(f"- Environment: {found['environment']}")
    if ci_note:
        lines.append(f"- CI: {ci_note}")
    return lines


__all__ = ["BY_TIME", "CHANGED", "EXACT", "FAILED", "NOT_RUN", "UNKNOWN", "commit_files", "content_differences",
           "evidence", "markdown"]
