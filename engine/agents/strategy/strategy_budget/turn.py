"""The budget of a turn: started with its machine, finished, and asked by the loop (gate)."""

from __future__ import annotations


from engine.core.service_views import ModelAccess
from engine.llm.speeds.identity import identity as speed_identity
from engine.llm.speeds.machine import _gpu_total_mb, current_machine  # noqa: F401  (moved down: the same functions)

from engine.agents.strategy.strategy_budget.common import MODE_AUTO, cold_prefill_stats, logger, mode_of
from engine.llm.speeds.store import machine_key, store_for  # noqa: F401
from engine.agents.strategy.strategy_budget.budget import TurnBudget


async def start_turn(services: ModelAccess, loop, *, model_name: str, user_text: str, time_budget_s: float | None,
                     started: float, score: int | None = None) -> TurnBudget | None:
    """
    Attaches the estimator to the loop (loop.strategy_budget): observes the model calls of the turn and gates the
    extra strategies. Never raises (None = today's behaviour).
    """
    try:
        settings = services.settings.agent
        mode = mode_of(settings)
        if time_budget_s and time_budget_s > 0:
            budget, source = float(time_budget_s), "request"
        else:
            budget, source = float(getattr(settings, "adaptive_strategies_budget_s", 0) or 0), "soft"
        model_id, machine = await speed_identity(services, model_name), await current_machine(services)
        budget_obj = TurnBudget(store=store_for(services), model=model_id, machine=machine, mode=mode, budget_s=budget,
                                budget_source=source, started=started, text=user_text, score=score,
                                max_steps=int(getattr(getattr(loop, "_config", None), "max_steps", 0) or 0),
                                cold_prefill=cold_prefill_stats(services.settings))
        budget_obj.loop = loop
        budget_obj.trace = getattr(loop, "_trace", None)
        budget_obj.recorder = getattr(loop, "task_recorder", None)
        if budget_obj.trace is not None:
            budget_obj.trace.add_observer(budget_obj.observer)
        loop.strategy_budget = budget_obj
        tool_context = getattr(loop, "_ctx", None)
        if tool_context is not None:
            tool_context.strategy_budget = budget_obj      # tools with a strategy of their own (arena) ask it too
        session = getattr(loop, "verification", None)
        if session is not None and hasattr(session, "heavy_gate"):
            session.heavy_gate = budget_obj.heavy_gate
            if source == "request" and hasattr(getattr(session, "budget", None), "follow_turn"):
                session.budget.follow_turn(budget_obj)      # the caller's deadline also ends the test runs
        if mode == MODE_AUTO and not budget_obj.measured:
            logger.debug("Adaptive strategies inactive: no measurement of %s on this machine yet", model_name)
        return budget_obj
    except Exception as exc:
        logger.warning("Adaptive strategy budget not started: %s", exc)
        return None


def finish_turn(loop, coding: bool) -> None:
    """End of a turn (after the final verification): the coding turn's profile is learned. Never raises."""
    budget = getattr(loop, "strategy_budget", None)
    if budget is None:
        return
    try:
        observer = budget.observer
        # a turn with steps of another model is not this model's profile: nothing rather than a mixed measure
        # (its calls were recorded one by one already) (review 2026-10-29)
        if coding and observer.steps and not getattr(observer, "other_model_steps", 0):
            budget.store.record_turn(budget.model, budget.machine, steps=observer.steps,
                                     wall_s=budget.clock() - budget.started, model_s=observer.model_s,
                                     first_prompt_tokens=observer.first_prompt)
        else:
            budget.store.save()
    except Exception as exc:
        logger.debug("Strategy profile not recorded: %s", exc)


def gate(loop) -> TurnBudget | None:
    budget = getattr(loop, "strategy_budget", None)
    return budget if isinstance(budget, TurnBudget) else None
