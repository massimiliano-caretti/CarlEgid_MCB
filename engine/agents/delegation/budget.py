"""
Step budget and model of a sub-agent run (I188).

Steps: before, every non-coder specialist got 20 steps whatever the effort. Now the effort of the turn decides
(fast 8, normal 20, deep / heavy 35); a domain agent's `max_steps` is a minimum, the sub-agent's context window a cap
(about one step per STEP_CONTEXT_TOKENS of context, never below MIN_CAP_STEPS: a small context is compacted sooner),
and agent.specialists.<name>.max_steps, when set, wins over everything. The coder keeps agent.coding_max_steps.

Model (agent.delegation_model_residency): a sub-agent's configured or preferred model is used only when it is already
loaded or fits next to the loaded model (engine/llm/residency/residency.py), so a delegation does not cost two model swaps on
one GPU; with deep / heavy effort the swap is accepted as before. Otherwise the chat's (resident) model runs it.
A model the owner marks as required (agent.specialists.<name>.model_required) follows model_policy.py instead.

Model by measured reliability (agent.run_model_by_reliability, OFF until the owner's A/B): before the residency rule,
an agent without a fixed model runs on the candidate with the best MEASURED tool-call reliability
(engine/llm/catalogue/tool_reliability.py preferred_run_model) among today's choice, the chat's model and the loaded
models: loaded ones first, never one that would evict the chat's model unless agent.run_model_may_evict. One INFO line
when it changes the model; off, or nothing measured, = today's choice.
"""

from __future__ import annotations

import logging
from typing import Any

from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

EFFORT_STEPS = {"fast": 8, "normal": 20, "deep": 35, "heavy": 35}
DEFAULT_STEPS = 20
STEP_CONTEXT_TOKENS = 1000
MIN_CAP_STEPS = 8
SWAP_EFFORTS = ("deep", "heavy")


def turn_effort(context: Any) -> str:
    """The effort of the turn that delegates (the main agent's, also inside a helper's caller)."""
    turn = getattr(context, "delegation", None)
    return str(getattr(turn, "effort", "") or getattr(context, "effort", "normal") or "normal")


def configured_steps(settings: Any, agent: str) -> int:
    """agent.specialists.<name>.max_steps (0 = not set)."""
    specialists = getattr(getattr(settings, "agent", None), "specialists", None) or {}
    try:
        return max(0, int((specialists.get(agent) or {}).get("max_steps") or 0))
    except (TypeError, ValueError):
        return 0


def step_budget(effort: str, *, agent_minimum: int = 0, configured: int = 0, context_tokens: int = 0) -> int:
    """Steps of one sub-agent run (see the module docstring)."""
    if configured > 0:
        return configured
    steps = max(EFFORT_STEPS.get(str(effort or "normal"), DEFAULT_STEPS), int(agent_minimum or 0))
    if context_tokens and context_tokens > 0:
        steps = min(steps, max(MIN_CAP_STEPS, int(context_tokens) // STEP_CONTEXT_TOKENS))
    return max(1, steps)


async def resident_choice(services: ModelAccess, candidate: Any, chat_model_name: str, effort: str) -> tuple[Any, str]:
    """
    (model to use, avoided) for a sub-agent whose chosen model is `candidate`. avoided "" = the candidate as chosen;
    otherwise the name of the candidate that would need a swap, replaced by the chat's (resident) model.
    """
    from engine.agents.delegation.options import residency_enabled

    if (candidate is None or getattr(candidate, "name", "") == chat_model_name
            or not residency_enabled(getattr(services, "settings", None)) or str(effort) in SWAP_EFFORTS):
        return candidate, ""
    residency = getattr(services, "residency", None)
    if residency is None:
        return candidate, ""
    try:
        if await residency.is_resident(candidate.name) or await residency.fits_alongside(candidate.name):
            return candidate, ""
    except Exception as exc:                   # unknown memory state: keep the resident model (no swap risk)
        logger.info("Residency of %s not checked: %s", candidate.name, exc)
    resident = await services.models.get(chat_model_name)
    if resident is None or not getattr(resident, "has_tools", False):
        return candidate, ""
    return resident, candidate.name


async def reliable_choice(services: ModelAccess, candidate: Any, chat_model_name: str, agent: str,
                          fixed: bool = False) -> tuple[Any, str]:
    """
    (model to use, replaced) for the sub-agent `agent` whose chosen model is `candidate`: the candidate with the best
    measured tool-call reliability among it, the chat's model and the loaded models (preferred_run_model's rules).
    replaced "" = the candidate as chosen (setting off, a fixed model, nothing measured, no better model); otherwise the
    name of the candidate that was replaced.
    """
    from engine.llm.catalogue.tool_reliability import by_reliability_enabled, preferred_run_model

    settings = getattr(services, "settings", None)
    if candidate is None or fixed or not by_reliability_enabled(settings):
        return candidate, ""
    loaded: list[str] = []
    fits: set[str] = set()
    residency = getattr(services, "residency", None)
    if residency is not None:
        try:
            loaded = [m.name for m in await residency.loaded() if not getattr(m, "is_embedding", False)]
            if candidate.name not in loaded and await residency.fits_alongside(candidate.name):
                fits.add(candidate.name)
        except Exception as exc:                   # unknown memory state: only the chat's model counts as loaded
            logger.info("Loaded models not read for the reliability choice: %s", exc)
    names = list(dict.fromkeys([candidate.name, chat_model_name, *loaded]))
    chosen = preferred_run_model(agent, names, loaded=loaded, fits=fits, chat_model=chat_model_name, services=services)
    if not chosen or chosen == candidate.name:
        return candidate, ""
    model = await services.models.get(chosen)
    if model is None or not getattr(model, "has_tools", False) or getattr(model, "source", "ollama") != "ollama":
        return candidate, ""
    from engine.llm.catalogue.tool_reliability import tool_call_reliability

    before, after = tool_call_reliability(candidate.name, services), tool_call_reliability(chosen, services)
    logger.info("Agent %s runs on %s instead of %s: measured tool-call reliability %s vs %s", agent, chosen,
                candidate.name, f"{after:.2f}" if after is not None else "?", f"{before:.2f}" if before is not None else "?")
    return model, candidate.name


async def run_model_choice(services: ModelAccess, candidate: Any, chat_model_name: str, effort: str, *, agent: str,
                           fixed: bool = False) -> tuple[Any, str]:
    """The model of a sub-agent run: the reliability choice (when on), then the residency rule (resident_choice)."""
    candidate, _ = await reliable_choice(services, candidate, chat_model_name, agent, fixed)
    return await resident_choice(services, candidate, chat_model_name, effort)
