"""
The cloud step's state in one answer: GET /api/system/cloud-step (Settings, next to the escalation settings; the CLI)
and the `cloud` part of `carlegid monitor` (engine/maintenance/live_monitor.py). Read only: no call, no write.

  status(settings, backend)   {"on", "model", "chain", "usable", "problem", "never_leaves", "approval", "max_steps",
                               "currency", "budget", "today": {...}, "price": {...} | None, "recent": [...]}

`problem` is the first reason the next stuck coding turn would NOT reach the cloud ("" = it would, after the local
steps): off, escalation_off, no_cloud_model, not_set_up, no_price, no_budget, never_leaves, budget_used.
A project's own never-leaves switch is not known here (it holds per chat): the turn says it when it applies.
"""

from __future__ import annotations

from typing import Any

from engine.agents.strategy.cloud_step import config, ledger

OFF, ESCALATION_OFF, NO_CLOUD_MODEL, NOT_SET_UP = "off", "escalation_off", "no_cloud_model", "not_set_up"
NO_PRICE, NO_BUDGET, NEVER_LEAVES, BUDGET_USED = "no_price", "no_budget", "never_leaves", "budget_used"
RECENT_DAYS = 7


def _set_up(backend: Any, model: str) -> bool:
    try:
        return backend is not None and bool(backend.handles(model)) and not backend.stays_local(model)
    except Exception:                                  # a backend that cannot answer: as not set up
        return False


def status(settings: Any, backend: Any = None) -> dict[str, Any]:
    """See the module docstring. `backend`: the remote models' backend (services.remote_models, None when off)."""
    from engine.coding.assist.escalation import escalation_off
    from engine.security.privacy.never_leaves import global_flag

    model = config.cloud_model(settings)
    found = config.price(settings, model) if model else None
    currency, budget = config.currency(settings), config.budget(settings)
    day = ledger.day(settings.paths.data_dir, None, currency)
    spent = float(day.get("spent") or 0)
    mixed = bool(day.get("mixed_currency")) or day.get("currency") != currency
    local_only = global_flag(settings)
    checks = ((OFF, not config.switched_on(settings)), (ESCALATION_OFF, escalation_off(config.agent_of(settings))),
              (NO_CLOUD_MODEL, not model), (NOT_SET_UP, not _set_up(backend, model)), (NO_PRICE, found is None),
              (NO_BUDGET, budget <= 0), (NEVER_LEAVES, local_only), (BUDGET_USED, mixed or spent >= budget))
    problem = next((code for code, failed in checks if failed), "")
    return {"on": config.switched_on(settings), "model": model, "chain": config.chain(settings),
            "usable": not problem, "problem": problem, "never_leaves": local_only,
            "approval": config.approval(settings), "max_steps": config.max_steps(settings), "currency": currency,
            "budget": budget,
            "today": {"date": day.get("date"), "spent": spent, "left": round(max(0.0, budget - spent), 6),
                      "calls": int(day.get("calls") or 0), "turns": int(day.get("turns") or 0),
                      "input_tokens": int(day.get("input_tokens") or 0),
                      "output_tokens": int(day.get("output_tokens") or 0),
                      "estimated_calls": int(day.get("estimated_calls") or 0), "mixed_currency": mixed},
            "price": {"input": found[0], "output": found[1], "per": "1M tokens"} if found else None,
            "recent": ledger.recent(settings.paths.data_dir, RECENT_DAYS)}


def monitor_part(settings: Any, backend: Any = None) -> dict[str, Any] | None:
    """The monitor's `cloud` part: None while the cloud step is off (the terminal shows nothing)."""
    if not config.switched_on(settings):
        return None
    found = status(settings, backend)
    return {key: found[key] for key in ("model", "usable", "problem", "currency", "budget", "never_leaves")} | {
        "spent": found["today"]["spent"], "calls": found["today"]["calls"]}


__all__ = ["BUDGET_USED", "ESCALATION_OFF", "NEVER_LEAVES", "NOT_SET_UP", "NO_BUDGET", "NO_CLOUD_MODEL", "NO_PRICE",
           "OFF", "monitor_part", "status"]
