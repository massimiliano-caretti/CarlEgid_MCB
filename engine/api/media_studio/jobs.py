"""
The Media studio's actions in progress and just finished (UNS-11), in memory only (gone at a restart: what they made
stays in the studio chat). One asyncio task per action; the page reads them from its event stream.

  StudioJobs.start(owner_key, job, work)   runs `work(job)` as a task; the job's state follows it
  StudioJobs.status(job, text, key, params)  a status line of the tool (ToolContext.status): the latest is kept
  StudioJobs.listed(owner_key)              the jobs of one account, newest first (at most KEEP per account)
  StudioJobs.stop(owner_key, job_id)        cancels a running job (the tools stop their programs on cancellation)
  StudioJobs.stop_chat(chat_id)             every job of a chat (a temporary studio chat that ends)
  StudioJobs.changed(owner_key)             an asyncio.Event set at the next change of that account's jobs

An account's key is its user id, or GUEST for this computer with nobody signed in.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)

GUEST = "_guest"
KEEP = 40
WAITING, RUNNING, DONE, FAILED, STOPPED = "waiting", "running", "done", "failed", "stopped"
ACTIVE = (WAITING, RUNNING)


@dataclass
class Job:
    id: str
    operation: str
    tab: str
    chat_id: str
    temporary: bool = False
    state: str = WAITING
    status: dict = field(default_factory=dict)       # {"text", "key"?, "params"?} of the tool's latest status line
    started: float = field(default_factory=time.time)
    finished: float | None = None
    text: str = ""
    files: list[dict] = field(default_factory=list)
    drafts: list[dict] | None = None
    error: str = ""
    task: asyncio.Task | None = field(default=None, repr=False)

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "operation": self.operation, "tab": self.tab, "chat_id": self.chat_id,
                "temporary": self.temporary, "state": self.state, "status": dict(self.status),
                "started": self.started, "finished": self.finished, "text": self.text, "files": list(self.files),
                "drafts": self.drafts, "error": self.error}


def owner_key(user_id: str | None) -> str:
    return user_id or GUEST


class StudioJobs:
    def __init__(self, keep: int = KEEP) -> None:
        self._keep = keep
        self._jobs: dict[str, deque[Job]] = {}
        self._events: dict[str, asyncio.Event] = {}

    # ---------------------------------------------------------------- reading
    def listed(self, key: str) -> list[dict]:
        return [job.public() for job in reversed(self._jobs.get(key, ()))]

    def get(self, key: str, job_id: str) -> Job | None:
        return next((job for job in self._jobs.get(key, ()) if job.id == job_id), None)

    def running(self, key: str) -> int:
        return sum(job.state in ACTIVE for job in self._jobs.get(key, ()))

    def changed(self, key: str) -> asyncio.Event:
        event = self._events.get(key)
        if event is None or event.is_set():
            event = self._events[key] = asyncio.Event()
        return event

    def _notify(self, key: str) -> None:
        event = self._events.pop(key, None)
        if event is not None:
            event.set()

    # ---------------------------------------------------------------- changing
    def start(self, key: str, job: Job, work: Callable[[Job], Awaitable[None]]) -> Job:
        jobs = self._jobs.setdefault(key, deque())
        jobs.append(job)
        while len(jobs) > self._keep:
            oldest = next((old for old in jobs if old.state not in ACTIVE), None)
            if oldest is None:
                break
            jobs.remove(oldest)
        job.task = asyncio.create_task(self._run(key, job, work), name=f"media-studio-{job.id}")
        self._notify(key)
        return job

    async def _run(self, key: str, job: Job, work: Callable[[Job], Awaitable[None]]) -> None:
        try:
            await work(job)
            if job.state in ACTIVE:
                job.state = DONE if not job.error else FAILED
        except asyncio.CancelledError:
            job.state = STOPPED
        except Exception as exc:                     # a failure of the action is the job's, never the engine's
            logger.warning("Media studio %s failed: %s", job.operation, type(exc).__name__)
            job.state, job.error = FAILED, job.error or f"{type(exc).__name__}: {str(exc)[:300]}"
        finally:
            job.finished, job.task = time.time(), None
            self._notify(key)

    def update(self, key: str, job: Job, **fields: Any) -> None:
        for name, value in fields.items():
            setattr(job, name, value)
        self._notify(key)

    def status(self, key: str, job: Job, text: str, extra: dict | None = None) -> None:
        self.update(key, job, status={"text": str(text)[:300], **(extra or {})})

    def stop(self, key: str, job_id: str) -> bool:
        job = self.get(key, job_id)
        if job is None or job.task is None:
            return False
        job.task.cancel()
        return True

    async def stop_chat(self, chat_id: str) -> int:
        tasks = [job.task for jobs in self._jobs.values() for job in jobs if job.chat_id == chat_id and job.task]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        return len(tasks)


_REGISTRY: StudioJobs | None = None


def registry() -> StudioJobs:
    """The process's registry (made at the first use: nothing exists until the page is used)."""
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = StudioJobs()
    return _REGISTRY
