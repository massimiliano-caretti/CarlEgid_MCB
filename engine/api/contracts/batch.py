"""Response contracts of the nightly batch jobs (engine/api/routes/chat/batch.py), read by carlegid_sdk.tonight (S3)."""

from __future__ import annotations

from engine.api.contracts import Contract


class BatchJob(Contract):
    id: str
    title: str
    folder: str
    pattern: str
    preset: str
    status: str                          # waiting | running | done | error | cancelled
    conversation_id: str | None
    counts: dict[str, int]               # files by state: pending, running, done, error, skipped
    total: int


class BatchJobList(Contract):
    window: str                          # the idle window the jobs run in, "HH:MM-HH:MM"
    presets: list[str]
    can_run_now: bool
    jobs: list[BatchJob]


class BatchJobFile(Contract):
    id: str
    job_id: str
    path: str
    status: str                          # pending | running | done | error | skipped
    output_path: str | None
    error: str | None


class Deleted(Contract):
    deleted: bool


__all__ = ["BatchJob", "BatchJobFile", "BatchJobList", "Deleted"]
