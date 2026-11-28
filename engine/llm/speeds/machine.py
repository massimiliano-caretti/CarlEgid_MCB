"""The machine key of this process (its hardware does not change while it runs) and the reading-speed switch."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from engine.llm.speeds.store import machine_key

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess

_MACHINE: list[str] = []            # the machine key of this process, computed once


def cold_prefill_stats(settings: Any) -> bool:
    """performance.cold_prefill_stats (on by default): estimates use the reading speed of the uncached prompt part."""
    return bool(getattr(getattr(settings, "performance", None), "cold_prefill_stats", True))


async def current_machine(services: "ModelAccess") -> str:
    if not _MACHINE:
        total = await _gpu_total_mb(services)
        if total is None:                         # a failed probe: never cached as "gpu0g" for the process's life
            return machine_key(0)
        _MACHINE.append(machine_key(total))
    return _MACHINE[0]


async def _gpu_total_mb(services: "ModelAccess") -> int | None:
    planner = getattr(services, "memory_planner", None)
    try:
        if planner is not None and hasattr(planner, "gpu"):
            memory = await planner.gpu()
        else:
            from engine.llm.residency.gpu_memory import query_gpu_memory
            memory = await query_gpu_memory()
        return int(memory.total_mb) if memory.available else 0     # no GPU: a confirmed 0
    except Exception:
        return None
