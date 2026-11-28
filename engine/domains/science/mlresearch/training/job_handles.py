"""
I213 M3: the OPAQUE job handle of a fine-tuning run, the MCP way of long-running work.

finetune_run start / resume returns at once with a job handle: "ftj_" + 256 random bits (secrets.token_urlsafe), so a
third party can neither enumerate nor guess one. It is valid for TTL_S (30 days) from the moment it is issued; an
expired or unknown handle is a tool execution error (the caller's finetune_read / finetune_run say why), never a
protocol error. The handle itself is never written anywhere: the run folder keeps only its SHA-256 in job.json, so a
copy of data/training does not hand out live handles. job.json survives an engine (or `carlegid mcp-serve`) restart:
the handle keeps working, which is what the 2026-07-28 tasks extension needs (task id = the job handle, persisted).

  job.json   {"handles": [{"sha256", "issued_at", "expires_at", "operation"}], "total_steps", "estimated_mb"}
             written by the engine only (one writer: no lock); at most MAX_HANDLES entries, the oldest dropped.

The run's own name (finetune_read list's "handle") keeps working for the owner's chats and the routes; resolve()
accepts both.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import time
from pathlib import Path

from engine.domains.science.mlresearch.training import run_files as files

JOB = "job.json"
PREFIX = "ftj_"
TTL_S = 30 * 24 * 3600
MAX_HANDLES = 20
RUN_NAME = re.compile(r"[\w.-]+")
JOB_HANDLE = re.compile(rf"{PREFIX}[A-Za-z0-9_-]{{20,100}}")
UNKNOWN, EXPIRED = "unknown", "expired"


def _digest(handle: str) -> str:
    return hashlib.sha256(handle.encode("utf-8")).hexdigest()


def iso(moment: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(moment))


def issue(run_dir: Path, operation: str, now: float | None = None, **facts) -> dict:
    """A new job handle for the run (start or resume); returns {"job", "issued_at", "expires_at", "ttl_s"}."""
    now = time.time() if now is None else now
    handle = PREFIX + secrets.token_urlsafe(32)
    record = files.read_json(Path(run_dir) / JOB)
    entry = {"sha256": _digest(handle), "issued_at": now, "expires_at": now + TTL_S, "operation": operation}
    handles = [*(record.get("handles") or []), entry][-MAX_HANDLES:]
    files.write_json(Path(run_dir) / JOB, {**record, **{k: v for k, v in facts.items() if v is not None},
                                           "handles": handles})
    return {"job": handle, "issued_at": iso(now), "expires_at": iso(now + TTL_S), "ttl_s": TTL_S}


def _entry(run_dir: Path, handle: str) -> dict | None:
    digest = _digest(handle)
    return next((entry for entry in files.read_json(run_dir / JOB).get("handles") or []
                 if entry.get("sha256") == digest), None)


def resolve(root: Path, value: str, now: float | None = None) -> tuple[Path | None, str]:
    """
    The run folder a job handle or a run name names: (run_dir, "") or (None, UNKNOWN / EXPIRED). A job handle is looked
    up by its digest in every run's job.json (a few runs: a scan, no index to keep in step).
    """
    value = str(value or "")
    root = Path(root)
    if JOB_HANDLE.fullmatch(value):
        now = time.time() if now is None else now
        for job in sorted(root.glob(f"*/{JOB}")):
            entry = _entry(job.parent, value)
            if entry is not None:
                return (job.parent, "") if float(entry.get("expires_at") or 0) > now else (None, EXPIRED)
        return None, UNKNOWN
    if RUN_NAME.fullmatch(value) and value not in (".", "..") and (root / value / files.RUN).is_file():
        return root / value, ""
    return None, UNKNOWN


def times(run_dir: Path, handle: str) -> dict | None:
    """{"job_issued_at", "job_expires_at"} (ISO 8601) of a job handle of this run, None for a run name."""
    entry = _entry(Path(run_dir), handle) if JOB_HANDLE.fullmatch(str(handle or "")) else None
    if entry is None:
        return None
    return {"job_issued_at": iso(float(entry["issued_at"])), "job_expires_at": iso(float(entry["expires_at"]))}


def refusal(value: str, reason: str) -> str:
    """The execution-error text of a handle that names nothing."""
    if reason == EXPIRED:
        return (f"this job handle has expired (a handle is valid {TTL_S // 86400} days from its start or resume): "
                "finetune_read list names the run")
    if value.startswith(PREFIX):
        return f"no fine-tuning job has the handle {value[:12]}... (unknown handle; finetune_read list names the runs)"
    return f"no fine-tuning run named {value} (finetune_read list)"


def facts(run_dir: Path) -> dict:
    """The job record's facts (total_steps, estimated_mb, issued handles count) without the digests."""
    record = files.read_json(Path(run_dir) / JOB)
    return {key: value for key, value in record.items() if key != "handles"}
