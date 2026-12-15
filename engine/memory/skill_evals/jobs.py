"""
The one Skill Creator job at a time (runs, an improvement draft, a blind comparison, the trigger queries, the
description loop), in the background, started only by the owner's click.

  start(kind, skill, work)   refused (JobBusy) while another job runs; work(progress, stopping) does the job and
                             returns its result; the job is tracked by the engine's background tracker (the shutdown
                             cancels it) and its state is kept in memory: kind, skill, state, done / total, current,
                             waiting, result, error
  cancel()                   stops the job: its current model call or run is cancelled at once, what was finished stays
  wait_turn(...)             before each run and each model call: while a person's chat turn runs (or a quiet benchmark holds the machine, an image generation runs or is queued,
                             a background GPU job such as a fine-tuning run holds a lease) the job waits, its state says
                             why; a call already sent is never cut for priority (a /v1 request waiting for a turn
                             is behind that turn, so it goes first too)
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from typing import TYPE_CHECKING, Any, Awaitable, Callable

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

POLL_S = 1.0
WAIT_CHAT, WAIT_QUIET, WAIT_GENERATION, WAIT_GPU_JOB = "chat", "quiet", "generation", "gpu_job"
_JOB: dict[str, Any] = {}


class JobBusy(RuntimeError):
    """Another Skill Creator job is running."""


class Stopped(Exception):
    """The owner cancelled the job."""


Work = Callable[[dict, asyncio.Event], Awaitable[dict]]


def running() -> bool:
    task = _JOB.get("task")
    return task is not None and not task.done()


def state() -> dict | None:
    """The job running, or the last one since the engine started (None before any)."""
    return dict(_JOB["state"]) if _JOB else None


def start(kind: str, skill: str, work: Work, *, total: int = 0) -> dict:
    if running():
        raise JobBusy(f"a Skill Creator job is running ({_JOB['state']['kind']})")
    progress: dict[str, Any] = {"id": secrets.token_urlsafe(8), "kind": kind, "skill": skill, "state": "running",
                                "done": 0, "total": total, "current": "", "waiting": "", "result": None, "error": "",
                                "started": time.time(), "ended": None}
    stopping = asyncio.Event()

    async def run() -> None:
        try:
            progress["result"] = await work(progress, stopping)
            progress["state"] = "finished"
        except (asyncio.CancelledError, Stopped):
            progress["state"] = "cancelled"
        except Exception as exc:                        # noqa: BLE001 - shown in the job's state
            logger.warning("Skill Creator job %s failed: %s", kind, exc, exc_info=True)
            progress.update(state="failed", error=f"{type(exc).__name__}: {exc}"[:400])
        finally:
            progress.update(waiting="", ended=time.time())

    from engine.core.background_tasks import background

    _JOB.clear()
    _JOB.update(state=progress, stop=stopping)
    _JOB["task"] = background.spawn(run(), name=f"skill-evals-{kind}")
    return dict(progress)


def cancel() -> bool:
    if not running():
        return False
    _JOB["stop"].set()
    _JOB["task"].cancel()
    return True


async def settled() -> None:
    """Waits for the job in progress to end (tests)."""
    task = _JOB.get("task")
    if task is not None:
        await asyncio.gather(task, return_exceptions=True)


def busy(services: ModelAccess, chat_running: Callable[[], bool] | None) -> str:
    """Why the machine is not free for a background model call now ("" = free). Memory reads only."""
    from engine.llm.residency import quiet

    residency = getattr(services, "residency", None)
    if (chat_running is not None and chat_running()) or bool(getattr(residency, "turn_active", False)):
        return WAIT_CHAT
    if quiet.active():
        return WAIT_QUIET
    gpu = getattr(getattr(services, "ollama", None), "gpu", None)
    if bool(getattr(gpu, "generation_busy", False)):
        return WAIT_GENERATION
    holders = getattr(gpu, "background_holders", None)
    if isinstance(holders, list) and holders:
        return WAIT_GPU_JOB
    return ""


async def wait_turn(services: ModelAccess, chat_running: Callable[[], bool] | None, progress: dict, stopping: asyncio.Event,
                    poll_s: float = POLL_S) -> None:
    """Returns when the machine is free; Stopped when the owner cancelled meanwhile."""
    while True:
        if stopping.is_set():
            raise Stopped()
        reason = busy(services, chat_running)
        if not reason:
            break
        progress["waiting"] = reason
        await asyncio.sleep(poll_s)
    progress["waiting"] = ""
