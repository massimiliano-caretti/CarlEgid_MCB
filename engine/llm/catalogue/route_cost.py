"""
Cost-aware routing: keep the model already loaded when a switch costs more than it gains.

The "auto" router sends every request with a "multi-step" keyword to the agent model, whatever is loaded. On a
machine where the fast and the agent model do not fit together that is a reload of the agent model, a full re-read of
the prompt, and then every step at the agent model's speed: in the traces the 30B MoE (29% on an 8 GB GPU) wrote at
~4 tokens/s and read ~200 tokens/s, so its steps took minutes, while its measured success on coding turns was not
better than the 4B's. 7 of 27 consecutive turn pairs switched model.

keep_resident (performance.cost_aware_routing, on by default) is asked only for the router's soft reasons (keywords,
a long request, the micro-classification), never for attachments, follow-ups, explicit choices or outcome
escalations, and only when the fast model is the one loaded and the agent model cannot stay loaded beside it
(residency.can_coexist is False). It then compares, all measured on this machine:
  gain   success rate of the agent model minus the fast model's, over all kinds of task (engine/llm/catalogue/model_tasks.py,
         each from model_tasks.MIN_SAMPLES counted turns; unknown until then);
  cost   predicted seconds of a turn: the agent model's load time plus its turn (first read of the prompt + learned
         steps x step cost, engine.llm.speeds Speeds with the uncached reading speed) over the fast model's turn.
The fast model stays when the gain is below performance.route_min_success_gain, or when the agent model is at least
performance.route_max_cost_ratio times slower per turn and the gain (if known) is below twice that. Unknown gain and
unknown cost change nothing. A fast-model turn that fails still sends the next turn to the agent model
(engine/llm/catalogue/route_outcomes.py), so a wrong "stay" costs one turn, not the task.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from engine.core.i18n import mark
from engine.core.service_views import ModelAccess, SettingsView

logger = logging.getLogger(__name__)

# The router's reasons that come from keywords or a guess (model_router.py); the others are kept as they are
SOFT_REASONS = ("multi-step task", "detailed request", "judged complex", "coding task")
REASON_KEPT = mark("model already loaded: switching costs more than it gains")


@dataclass
class RouteJudgement:
    stay: bool
    gain: float | None = None
    cost_ratio: float | None = None
    detail: dict = field(default_factory=dict)


def _settings(services: SettingsView):
    return getattr(getattr(services, "settings", None), "performance", None)


def enabled(services: SettingsView) -> bool:
    return bool(getattr(_settings(services), "cost_aware_routing", True))


def success_rate(table: dict) -> float | None:
    """Overall success rate of a model_tasks table (only the kinds measured enough), None when nothing is."""
    ok = failed = 0
    for counts in (table.get("kinds") or {}).values():
        if counts.get("measured"):
            ok, failed = ok + int(counts.get("ok") or 0), failed + int(counts.get("failed") or 0)
    return ok / (ok + failed) if ok + failed else None


def turn_seconds(speeds: Any, loaded: bool) -> float:
    """Predicted seconds of a turn on a model: (load) + first read + learned steps x step cost."""
    load = 0.0 if loaded else float(getattr(speeds, "load_s", None) or 0.0)
    return load + speeds.run_s(speeds.turn_steps)


def judge(gain: float | None, cost_ratio: float | None, min_gain: float, max_ratio: float) -> bool:
    """True = stay on the loaded model (see the module docstring)."""
    if gain is not None and gain < min_gain:
        return True
    if cost_ratio is not None and max_ratio > 0 and cost_ratio >= max_ratio:
        return gain is None or gain < 2 * min_gain
    return False


async def judge_switch(services: ModelAccess, fast: str, agent: str) -> RouteJudgement:
    """Measured gain and cost of leaving the loaded `fast` model for `agent` (no fixed speeds)."""
    from engine.llm.speeds.store import Speeds, store_for
    from engine.llm.speeds.machine import cold_prefill_stats, current_machine
    from engine.llm.catalogue import model_tasks

    settings = _settings(services)
    min_gain = float(getattr(settings, "route_min_success_gain", 0.10) or 0)
    max_ratio = float(getattr(settings, "route_max_cost_ratio", 4.0) or 0)
    machine = await current_machine(services)
    tasks = model_tasks.store_for(services)
    fast_rate = success_rate(tasks.table(fast, machine))
    agent_rate = success_rate(tasks.table(agent, machine))
    gain = agent_rate - fast_rate if fast_rate is not None and agent_rate is not None else None
    cold = cold_prefill_stats(getattr(services, "settings", None))
    speeds = store_for(services)
    fast_speeds = Speeds.from_entry(speeds.entry(fast, machine), cold)
    agent_speeds = Speeds.from_entry(speeds.entry(agent, machine), cold)
    ratio = None
    detail: dict = {"fast_rate": fast_rate, "agent_rate": agent_rate}
    if fast_speeds is not None and agent_speeds is not None:
        fast_s, agent_s = turn_seconds(fast_speeds, loaded=True), turn_seconds(agent_speeds, loaded=False)
        ratio = agent_s / fast_s if fast_s > 0 else None
        detail.update(fast_turn_s=round(fast_s), agent_turn_s=round(agent_s))
    return RouteJudgement(judge(gain, ratio, min_gain, max_ratio), gain, ratio, detail)


async def keep_resident(services: ModelAccess, reason: str, model: str, fast: str, agent: str) -> RouteJudgement | None:
    """The judgement when the router's choice of `agent` should become `fast` (stay=True), else None. Never raises."""
    try:
        if not enabled(services) or model != agent or str(reason) not in SOFT_REASONS:
            return None
        residency = getattr(services, "residency", None)
        if residency is None:
            return None
        resident = await residency.resident_model()
        if resident is None or resident.name != fast or await residency.is_resident(agent):
            return None
        if await residency.can_coexist([fast, agent]) is not False:
            return None                                   # both fit: no reload, nothing to weigh
        judgement = await judge_switch(services, fast, agent)
        logger.info("Router cost check %s -> %s: gain %s, cost x%s -> %s", fast, agent,
                    None if judgement.gain is None else round(judgement.gain, 2),
                    None if judgement.cost_ratio is None else round(judgement.cost_ratio, 1),
                    "stay" if judgement.stay else "switch")
        return judgement if judgement.stay else None
    except Exception as exc:                              # a help: the router's choice stands
        logger.debug("Router cost check skipped: %s", exc)
        return None
