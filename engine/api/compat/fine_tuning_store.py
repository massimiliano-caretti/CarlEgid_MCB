"""
The records behind /v1/files and /v1/fine_tuning/jobs (proposal item 07): small JSON files under
<training_root>/api/, written atomically (run_files.write_json) under one lock. Standard library only.

  files.json           {"files": [record]}       an uploaded training file: id, user, name, bytes, sha256, purpose,
                                                  created_at, examples, the validation summary
  files/<id>.jsonl                                the bytes as uploaded (GET /v1/files/{id}/content returns them);
                                                  files/<id>.csv: a finished job's step metrics (its result file)
  jobs.json            {"jobs": [record]}         a job: id, user, the request, the run's name, the queue entry,
                                                  the state the API set (cancelled, paused, failed) and its reason
  events/<id>.jsonl                               the job's lifecycle events, appended once each, never rewritten

Every record carries the account that made it; every read is filtered by it (an id of another account is unknown,
never "forbidden": nothing says it exists). Nothing here is ever removed for good: a deleted file goes to CarlEgid's
Trash (fine_tuning.py), its record keeps `deleted_at`.
"""

from __future__ import annotations

import secrets
import threading
import time
from pathlib import Path
from typing import Any

from engine.domains.science.mlresearch.training import run_files

API, FILES, JOBS, EVENTS = "api", "files.json", "jobs.json", "events"
FILE_PREFIX, JOB_PREFIX, EVENT_PREFIX = "file-", "ftjob-", "ftevent-"
_lock = threading.Lock()


def root(settings: Any) -> Path:
    from engine.domains.science.mlresearch.training.run_record import training_root

    return training_root(settings) / API


def new_id(prefix: str) -> str:
    return prefix + secrets.token_hex(12)


def _key(user_id: str | None) -> str:
    return user_id or ""


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #

def blob_path(base: Path, file_id: str, suffix: str = ".jsonl") -> Path:
    return Path(base) / "files" / f"{file_id}{suffix}"


def blob_of(base: Path, record: dict) -> Path:
    """The stored bytes of a file record (an upload: .jsonl; a job's result: .csv)."""
    return Path(base) / "files" / str(record.get("blob") or f"{record['id']}.jsonl")


def _files(base: Path) -> list[dict]:
    return list(run_files.read_json(Path(base) / FILES).get("files") or [])


def add_file(base: Path, record: dict) -> dict:
    with _lock:
        run_files.write_json(Path(base) / FILES, {"files": [*_files(base), record]})
    return record


def files_of(base: Path, user_id: str | None, purpose: str = "") -> list[dict]:
    """The account's files, newest first (deleted ones left out)."""
    found = [item for item in _files(base) if item.get("user") == _key(user_id) and not item.get("deleted_at")
             and (not purpose or item.get("purpose") == purpose)]
    return sorted(found, key=lambda item: (item.get("created_at") or 0, item["id"]), reverse=True)


def get_file(base: Path, user_id: str | None, file_id: str) -> dict | None:
    return next((item for item in files_of(base, user_id) if item["id"] == file_id), None)


def mark_file_deleted(base: Path, file_id: str) -> None:
    with _lock:
        items = [{**item, "deleted_at": time.time()} if item["id"] == file_id else item for item in _files(base)]
        run_files.write_json(Path(base) / FILES, {"files": items})


# --------------------------------------------------------------------------- #
# Jobs
# --------------------------------------------------------------------------- #

def _jobs(base: Path) -> list[dict]:
    return list(run_files.read_json(Path(base) / JOBS).get("jobs") or [])


def add_job(base: Path, record: dict) -> dict:
    with _lock:
        run_files.write_json(Path(base) / JOBS, {"jobs": [*_jobs(base), record]})
    return record


def jobs_of(base: Path, user_id: str | None) -> list[dict]:
    """The account's jobs, newest first."""
    found = [item for item in _jobs(base) if item.get("user") == _key(user_id)]
    return sorted(found, key=lambda item: (item.get("created_at") or 0, item["id"]), reverse=True)


def all_jobs(base: Path) -> list[dict]:
    return _jobs(base)


def get_job(base: Path, user_id: str | None, job_id: str) -> dict | None:
    return next((item for item in jobs_of(base, user_id) if item["id"] == job_id), None)


def update_job(base: Path, job_id: str, **changes) -> dict | None:
    """Merges `changes` into the job's record; returns the new record (None when there is no such job)."""
    with _lock:
        items, found = _jobs(base), None
        for index, item in enumerate(items):
            if item["id"] == job_id:
                found = items[index] = {**item, **changes}
        if found is not None:
            run_files.write_json(Path(base) / JOBS, {"jobs": items})
    return found


# --------------------------------------------------------------------------- #
# Lifecycle events
# --------------------------------------------------------------------------- #

def events_path(base: Path, job_id: str) -> Path:
    return Path(base) / EVENTS / f"{job_id}.jsonl"


def add_event(base: Path, job_id: str, message: str, level: str = "info", data: dict | None = None,
              kind: str = "message", at: float | None = None) -> dict:
    moment = at if at is not None else time.time()
    event = {"id": new_id(EVENT_PREFIX), "created_at": int(moment), "at": moment, "level": level,
             "message": str(message)[:2000], "data": data or {}, "type": kind}
    with _lock:
        run_files.append_line(events_path(base, job_id), event)
    return event


def events(base: Path, job_id: str) -> list[dict]:
    """The job's lifecycle events, oldest first ("at": the exact time that orders events of the same second)."""
    return run_files.read_lines(events_path(base, job_id))
