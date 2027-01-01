"""
"auto" on total time (RT-6, engines.total_time_selector, off by default; routing.resolve calls choose() instead of
choose_engine() only when the chat turn brought a workload, i.e. only with the switch on: off, nothing of this module
is imported and the old rule decides exactly as before). A manual engine never reaches it: the user's choice wins.

  candidates   today's engine and the engines the owner ACCEPTED for these weights (proposals.AutoTable.measures:
               valid measures of RT-4's method, of the name this turn would be served as); fewer than two: today's
  capabilities each candidate's model (the model list, else its server's declared endpoint) must have what the turn
               needs (tools, pictures, thinking; model_states.missing for tools and pictures) and a context window of
               at least the prompt plus the answer, before any time is compared; unknown is not missing
  state        the engine holding the GPU now (routing._loaded_engine) and whether it holds THESE weights (warm), the
               chat's last engine (its prompt cache), what must be released and, with RT-2's coordinator, the
               requests to wait for and a GPU another running turn holds (that engine is not a candidate)
  health       engine_health.py from the live metrics' records: recent failures (decaying) and anomalous speeds
  decision     total_time.estimate per candidate, total_time.decide (hysteresis, minimum residency, agent affinity)

Every decision is recorded with its numbers in the turn's trace (turn_route.note_selection: the "engine" decision of
RT-3 carries it as "selection"), whatever it decides, for the audit and LAB-2.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

from engine.llm.engines import LLAMACPP, SERVERS
from engine.llm.engines import engine_health, total_time as tt, turn_route

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)


def speeds_of(result: Any) -> tt.Speeds:
    """A calibration Result (RT-4) as the speeds the estimate reads: warm medians, the cold load's median and p95."""
    cold = getattr(result, "cold", None) or {}
    return tt.Speeds(ttft_s=float(result.ttft_s), decode_tps=float(result.decode_tps),
                     prompt_tps=float(result.prompt_tps or 0.0), load_s=float(result.load_s or 0.0),
                     load_p95_s=float((cold.get("load_s") or {}).get("p95") or 0.0))


def _warm(selector: Any, engine: str, target: str, loaded: str) -> bool:
    """`engine` holds THESE weights now (routing._loaded_engine named it the GPU's holder; Ollama only for the model)."""
    if engine != loaded:
        return False
    if engine == LLAMACPP:
        server = getattr(getattr(selector._services, "llamacpp", None), "_server", None)
        return getattr(server, "model", target) == target
    if engine in SERVERS:
        owned = selector.lifecycle.owned(engine)
        return owned is None or not owned.model_id or owned.model_id == target.rpartition("@")[0]
    return True


async def _capabilities(services: ModelAccess, engine: str, target: str) -> tuple[Any, int]:
    """(an object with .capabilities, context window) of `target` on `engine`; (None, 0) = not known."""
    found = await services.models.get(target)
    endpoint = (getattr(getattr(services, "remote_models", None), "endpoints", {}) or {}).get(engine) \
        if engine in SERVERS else None
    window = int(getattr(endpoint, "context_window", 0) or 0)
    if found is not None and getattr(found, "capabilities", None) is not None:
        return found, window or int(getattr(found, "context_length", 0) or 0)
    if endpoint is None:
        return None, 0
    from types import SimpleNamespace

    have = [name for name, on in (("tools", getattr(endpoint, "tools", False)),
                                  ("vision", getattr(endpoint, "vision", False)),
                                  ("thinking", getattr(endpoint, "reasoning", False))) if on]
    return SimpleNamespace(capabilities=have), window


async def lacking(services: ModelAccess, engine: str, target: str, model: str, work: tt.Workload) -> str:
    """What `target` on `engine` lacks for the turn ("" = nothing, or not known)."""
    if target == model:
        return ""                                        # the turn's own model: what it was asked for
    found, window = await _capabilities(services, engine, target)
    if found is None:
        return ""
    from types import SimpleNamespace

    from engine.llm.engines.model_states import missing

    wanted = SimpleNamespace(capabilities=list(work.needs))
    problem = missing(wanted, found, "vision" in work.needs)
    if not problem and "thinking" in work.needs and "thinking" not in set(found.capabilities or ()):
        problem = "lacks thinking"
    need = work.prompt_tokens + work.output_tokens
    if not problem and window and need > window:
        problem = f"a context of {window} tokens, the turn needs about {need}"
    return problem


def _queue(coordinator: Any, runtime: str, records: list[dict]) -> float:
    if coordinator is None or not runtime:
        return 0.0
    try:
        busy = int(coordinator.active(runtime) or 0)
    except Exception:                                    # a coordinator that cannot tell: nothing to wait for
        return 0.0
    return busy * engine_health.typical_e2e(runtime, records) if busy else 0.0


def _blocked(coordinator: Any, holder: str) -> str:
    if coordinator is None or not holder:
        return ""
    try:
        others = int(coordinator.reserved_by_others(holder) or 0)
    except Exception:
        return ""
    return f"{holder} holds the GPU for {others} other running turn(s)" if others else ""


async def choose(selector: Any, table: Any, context: Any) -> tuple[str, bool, str]:
    """(engine, calibrated, reason) for an "auto" turn; the decision is noted for the turn's trace."""
    started = time.perf_counter()
    work: tt.Workload = context.workload
    selection: dict[str, Any] = {"rule": "total_time", "task": work.task, "prompt_tokens": work.prompt_tokens,
                                 "fresh_tokens": work.fresh_tokens, "output_tokens": work.output_tokens,
                                 "calls": work.calls, "turns": work.turns, "needs": list(work.needs),
                                 "sources": dict(work.sources), "today": context.today,
                                 "loaded": context.loaded_engine}
    memory, loaded = engine_health.MEMORY, context.loaded_engine
    measures = table.measures(context) if hasattr(table, "measures") else {}
    if not measures:
        memory.note(work.conversation, context.model, context.today, switched=context.today != loaded)
        return _done(selection, context.today, False, "nothing to compare: today's choice", started)
    from engine.llm.engines.turn_workload import records as live_records

    records = live_records()
    coordinator = getattr(selector, "_coordinator", None)
    last = memory.served(work.conversation, context.model)
    targets = {engine: (context.targets or {}).get(engine) or result.target or context.model
               for engine, result in measures.items()}
    healths = engine_health.healths({engine: result.decode_tps for engine, result in measures.items()},
                                    {context.model, *targets.values()}, records)
    estimates: list[tt.Estimate] = []
    incumbent = ""
    for engine, result in measures.items():
        target = targets[engine]
        problem = await lacking(selector._services, engine, target, context.model, work)
        if problem:
            estimates.append(tt.excluded(engine, problem))
            continue
        warm = _warm(selector, engine, target, loaded)
        incumbent = engine if warm else incumbent
        state = tt.State(warm=warm, prefix=warm and last == engine, queue_s=_queue(
            coordinator, engine if warm else (loaded or engine), records))
        if not warm and loaded:
            state.release = {loaded: tt.RELEASE_S.get(loaded, 1.0)}
            state.blocked = _blocked(coordinator, loaded)
        estimates.append(tt.estimate(engine, speeds_of(result), work, state, healths[engine]))
    same = not (incumbent and hasattr(table, "other_file") and table.other_file(context.model, incumbent))
    verdict = tt.decide(estimates, today=context.today, incumbent=incumbent, task=work.task,
                        incumbent_age_s=memory.age(incumbent) if incumbent else None, same_weights=same)
    selection.update(incumbent=incumbent, candidates=[found.to_dict() for found in estimates])
    memory.note(work.conversation, context.model, verdict.engine, switched=verdict.engine != loaded)
    return _done(selection, verdict.engine, verdict.engine != context.today, verdict.reason, started)


def _done(selection: dict[str, Any], engine: str, calibrated: bool, reason: str, started: float
          ) -> tuple[str, bool, str]:
    selection.update(chosen=engine, reason=reason, cost_us=round((time.perf_counter() - started) * 1e6, 1))
    turn_route.note_selection(selection)
    logger.debug("Engine on total time: %s (%s)", engine, reason)
    return engine, calibrated, reason


__all__ = ["choose", "lacking", "speeds_of"]
