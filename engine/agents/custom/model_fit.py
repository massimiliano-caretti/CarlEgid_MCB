"""
Whether a custom agent's own model fits this computer (engine/agents/custom/turn.py agent_model): the memory planner's
estimate of its weights plus the KV cache of the minimum context (engine/llm/residency/memory_planner), compared with
the whole GPU memory (a turn on the agent's model replaces the loaded one, as any model choice does), or with a share
of the RAM on a computer without GPU information. Unknown size or no planner: it fits (the rule before the check).
"""

from __future__ import annotations

import logging
from typing import Any

from engine.core.service_views import ModelAccess

logger = logging.getLogger("engine.agents.custom.turn")

# Without GPU information the model lives in RAM: weights + cache within this share of it (the assist's offload share)
RAM_SHARE = 0.7


# --------------------------------------------------------------------------- #
# Fit check
# --------------------------------------------------------------------------- #

async def model_fits(services: ModelAccess, model: Any) -> tuple[bool, str]:
    """(fits, why not) of `model` on this computer; (True, "") when nothing can be measured."""
    planner = getattr(services, "memory_planner", None)
    if planner is None or not getattr(model, "size_bytes", None):
        return True, ""
    try:
        from engine.llm.residency.memory_planner.policy import minimum_context

        estimate = await planner.fit_estimate(model, minimum_context())
        gpu = await planner.gpu()
    except Exception as exc:                              # an estimate: never a reason to refuse the agent's model
        logger.debug("Fit of %s not estimated: %s", getattr(model, "name", model), exc)
        return True, ""
    needed = int(estimate.get("needed_mb") or 0)
    if not needed:
        return True, ""
    if getattr(gpu, "available", False):
        total = int(getattr(gpu, "total_mb", 0) or 0)
        return (True, "") if needed <= total else (False, f"{needed} MB needed, the GPU has {total} MB")
    from engine.sandbox.core.detection import total_memory_mb

    ram = int(total_memory_mb() or 0)
    if not ram or needed <= ram * RAM_SHARE:
        return True, ""
    return False, f"{needed} MB needed, {int(ram * RAM_SHARE)} MB of RAM usable"
