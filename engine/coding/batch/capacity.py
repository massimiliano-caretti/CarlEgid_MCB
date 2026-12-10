"""
How many `carlegid batch` items may run at once on this engine, from measured figures (read only, nothing started):

  model      the requests the batch model's server serves at once (parallel_slot.server_slots: OLLAMA_NUM_PARALLEL,
             llamacpp.parallel). Every item's model steps go through those slots; one item more than the slots keeps
             the model busy while another item runs its tests or tools (CPU). More would only wait for the model
             while holding RAM and a turn slot: on one GPU, parallel requests make every request slower
             (docs/SCALE_OUT.md, measured)
  RAM        MemAvailable now, minus RESERVE_RAM_MB for the engine, the desktop and the model server's own growth,
             divided by what one session may take (session_ram_mb: its tests, language server, sandbox or container;
             an allowance, DEFAULT_SESSION_RAM_MB unless the caller passes its own)
  turns      the engine's free turn slots (server.max_parallel_turns minus the turns running now): an item beyond
             them waits in the engine's queue and blocks the other chats
  VRAM       reported (nvidia-smi, free and total) for the summary; it does not change the count: the slots' KV cache
             is reserved when the model loads, so a second turn on the same model costs no VRAM

jobs = max(1, min(model slots + 1, RAM fits, free turn slots)); the CLI lowers it further with --jobs, never raises
it. `ram_fits` is measured again before each new item starts while others run (the RAM the running sessions took is
then already out of MemAvailable): no room, the item waits.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess, SettingsView

DEFAULT_SESSION_RAM_MB = 1536        # one session's tests / language server / sandbox: an allowance, not a measure
RESERVE_RAM_MB = 4096                # left free for the engine, the desktop and the model server
MAX_JOBS = 8


async def measure(services: ModelAccess, runner: Any, model: str = "", session_ram_mb: int = 0) -> dict[str, Any]:
    """The capacity answer (see the module docstring); every figure that cannot be read is None, never invented."""
    from engine.llm.residency.gpu_memory import query_gpu_memory, query_ram_memory
    from engine.llm.residency.parallel_slot import server_slots

    model = model.strip() or str(getattr(getattr(services.settings, "ollama", None), "default_model", "") or "")
    per_session = int(session_ram_mb) if session_ram_mb and session_ram_mb > 0 else DEFAULT_SESSION_RAM_MB
    ram = await asyncio.to_thread(query_ram_memory)
    try:
        gpu = await query_gpu_memory()
    except Exception:                               # no nvidia-smi answer: the VRAM is unknown, the rest still counts
        gpu = None
    try:
        slots = max(1, int(server_slots(services, model)))
    except Exception:
        slots = 1
    available = int(ram.get("available_mb") or 0) if ram else 0
    ram_fits = max(0, (available - RESERVE_RAM_MB) // per_session) if available else None
    turns = turn_slots(services, runner)
    limits = {"model": slots + 1, "ram": ram_fits, "turns": turns["free"]}
    counted = [value for value in limits.values() if value is not None]
    jobs = max(1, min([MAX_JOBS, *counted]))
    return {
        "model": model, "model_slots": slots, "session_ram_mb": per_session, "reserve_ram_mb": RESERVE_RAM_MB,
        "ram": {"total_mb": ram.get("total_mb"), "available_mb": ram.get("available_mb")} if ram else None,
        "vram": ({"total_mb": gpu.total_mb, "free_mb": gpu.free_mb} if gpu is not None and gpu.available else None),
        "turn_slots": turns, "ram_fits": ram_fits, "jobs": jobs, "limited_by": limited_by(limits, jobs),
        "session_container": bool(getattr(getattr(services.settings, "sandbox", None), "session_container", False)),
    }


def turn_slots(services: SettingsView, runner: Any) -> dict[str, Any]:
    """{max, running, free} of the engine's turn slots (running / free None when the runner cannot say)."""
    most = max(1, int(getattr(getattr(services.settings, "server", None), "max_parallel_turns", 1) or 1))
    live = getattr(runner, "live_turns", None)
    try:
        running = len(live()) if callable(live) else None
    except Exception:
        running = None
    return {"max": most, "running": running, "free": max(0, most - running) if running is not None else None}


def limited_by(limits: dict[str, int | None], jobs: int) -> list[str]:
    """Which measures set the count (several when equal): the summary says why the queue is this wide."""
    return [name for name, value in limits.items() if value is not None and max(1, value) == jobs] or ["cap"]
