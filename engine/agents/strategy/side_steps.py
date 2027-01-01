"""
Learned usefulness of the pre-act side questions of a coding turn (agent.side_step_learning; P2-10 3b, 2026-10-25).

The fault-localization symbol pick (localization/picks.py) and the spec inference (spec_inference.py) each ask the
turn's model one side question with the whole turn prompt before the first step, within their own time budget (45 s
and 30 s). Measured on an 8 GB GPU with qwen3-coder:30b (llama.cpp, experts in RAM: ~118 tok/s reading a cold
prompt of ~13k tokens): in 25 recorded localizations the model step never gave a usable pick (14 timeouts in the
log), the spec 4 timeouts; together ~75 s of every coding turn spent for nothing before the first action.

Each outcome is recorded per (model as the speed identity names it, machine, step): useful = the step gave something
the turn used. After FAILS_TO_SKIP consecutive useless outcomes the step is skipped (the deterministic part still
runs), and tried again once every RETRY_EVERY skips, so a faster machine, a cached prompt or another model learns it
back. A useful outcome resets the count. Unknown = run (as before). Kept in <data>/side_steps.json, small and atomic.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

FILE_NAME = "side_steps.json"
FAILS_TO_SKIP = 3
RETRY_EVERY = 5
LOCALIZATION, SPEC = "localization", "spec"
_LOCK = threading.Lock()


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "side_step_learning", False))


def _path(services: SettingsView) -> Path:
    return Path(services.settings.paths.data_dir) / FILE_NAME


def _identity(loop: Any) -> str | None:
    """model|machine of the turn's speed identity (strategy_budget), None when not known."""
    from engine.agents.strategy import strategy_budget
    budget = strategy_budget.gate(loop)
    if budget is None or not budget.model or not budget.machine:
        return None
    return f"{budget.model}|{budget.machine}"


def _load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path: Path, data: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
        os.replace(temporary, path)
    except OSError as exc:
        logger.debug("Side-step outcomes not saved: %s", exc)


def should_run(loop: Any, step: str) -> bool:
    """Whether the side question of `step` runs in this turn (True when off, unknown or due for a retry)."""
    services = loop._services
    identity = _identity(loop) if enabled(services.settings) else None
    if identity is None:
        return True
    with _LOCK:
        path = _path(services)
        data = _load(path)
        entry = data.setdefault(f"{identity}|{step}", {})
        if int(entry.get("fails", 0)) < FAILS_TO_SKIP:
            return True
        entry["skipped"] = int(entry.get("skipped", 0)) + 1
        retry = entry["skipped"] % RETRY_EVERY == 0
        _save(path, data)
    if not retry:
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("side_step_skipped", f"{step}: {entry['fails']} useless in a row on this model / machine",
                        problem=False)
    return retry


def record(loop: Any, step: str, useful: bool) -> None:
    """The outcome of a side question that ran. Never raises."""
    try:
        services = loop._services
        identity = _identity(loop) if enabled(services.settings) else None
        if identity is None:
            return
        with _LOCK:
            path = _path(services)
            data = _load(path)
            entry = data.setdefault(f"{identity}|{step}", {})
            entry["fails"] = 0 if useful else int(entry.get("fails", 0)) + 1
            entry["useful" if useful else "useless"] = int(entry.get("useful" if useful else "useless", 0)) + 1
            if useful:
                entry["skipped"] = 0
            _save(path, data)
    except Exception as exc:
        logger.debug("Side-step outcome not recorded: %s", exc)
