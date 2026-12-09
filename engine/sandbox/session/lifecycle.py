"""
The engine's hooks of the session containers: the scheduler's job (engine/app/main.py), the chat's deletion
(engine/api/chat_deletion.py), the engine's shutdown and the memory release (engine/app/release.py).

  system_job(settings)          configures the registry (this engine's data folder) and returns the job: its first
                                run removes the containers a previous run left (cleanup at start), every run stops
                                the idle ones. None while the feature is off and no previous run left any
  close_conversation(chat)      the chat's containers stop with the chat
  close_all()                   at shutdown: none outlives the engine
Nothing here imports the registry while the feature is off and was never used (it is looked up in sys.modules), so
the feature off costs the engine's start nothing.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import Any, Awaitable, Callable

IDLE_TICK_S = 60.0
MANAGER_MODULE = "engine.sandbox.session.manager"
MARKER = "session_containers.json"          # = manager.MARKER (not imported: the feature off imports nothing)


def system_job(settings: Any) -> Callable[[], Awaitable[None]] | None:
    sandbox = getattr(settings, "sandbox", None)
    on = bool(getattr(sandbox, "session_container", False))
    if not on and not (Path(os.path.realpath(str(settings.paths.data_dir))) / MARKER).is_file():
        return None
    from engine.sandbox.core.container import engine_for
    from engine.sandbox.session.manager import MANAGER

    MANAGER.configure(settings.paths.data_dir)
    engine = engine_for(settings.agent) if on else None
    idle_s = float(getattr(sandbox, "container_idle_s", 900) or 900)
    state = {"cleaned": False}

    async def tick() -> None:
        if not state["cleaned"]:
            state["cleaned"] = True
            await asyncio.to_thread(MANAGER.cleanup_stale, engine)
        if on:
            await asyncio.to_thread(MANAGER.close_idle, idle_s)

    return tick


def _manager() -> Any:
    module = sys.modules.get(MANAGER_MODULE)
    return getattr(module, "MANAGER", None) if module is not None else None


async def close_conversation(chat: str) -> int:
    registry = _manager()
    if registry is None or not registry.count():
        return 0
    return await asyncio.shield(asyncio.to_thread(registry.close_conversation, chat))


async def close_all() -> int:
    registry = _manager()
    if registry is None or not registry.count():
        return 0
    return await asyncio.to_thread(registry.close_all)


def count() -> int:
    registry = _manager()
    return registry.count() if registry is not None else 0


async def release_idle() -> int:
    """"Free idle memory now": the session containers running nothing are stopped."""
    registry = _manager()
    if registry is None:
        return 0
    return await asyncio.to_thread(registry.close_idle, 0)


__all__ = ["IDLE_TICK_S", "close_all", "close_conversation", "count", "release_idle", "system_job"]
