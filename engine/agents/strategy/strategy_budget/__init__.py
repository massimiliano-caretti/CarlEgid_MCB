"""
Adaptive cost estimator of the EXTRA coding strategies (TODO Q2): are they affordable in this turn, on this machine?

The extra strategies (best-of-N, tree search, the Agentless safe mode, and at "thorough" verification the mutation
testing and the forced full test suite) multiply the work of a turn. On a machine where the model runs slowly (e.g. a
30B coding model mostly on the CPU) they make tasks time out; on a fast one they are cheap. Instead of changing their
defaults, every turn estimates their cost in seconds from MEASURED data and turns them off (never on) when:
  - the estimated cost exceeds SHARE of the time left in the turn's budget, or
  - the task is simple (difficulty score / request features / Intent Contract action / what the turn needed).

Inputs (all measured or configured, nothing tuned for one machine):
  speed       prefill and generation tokens/s from the durations of every real call (turn trace observer), per model
              identity (name@digest+backend, speed_identity.py) + machine (CPUs, RAM, GPU memory), in
              data/strategy_speeds.json; the reading speed counts only the uncached prompt tokens (prefill_cache.py)
  profile     per-step prompt / generated tokens, the first (cold) prompt, the non-model seconds per step (tools,
              tests, verification) and the steps of a coding turn: learned from past turns, conservative defaults
              until then; the measured elapsed time of past safe-mode runs
  budget      the turn's time budget: the request's time_budget_s (the coding benchmark sends its task timeout),
              else agent.adaptive_strategies_budget_s; the step limit of the turn bounds the reserve for the loop
  difficulty  difficulty.py (auto-effort score, request features), the Intent Contract action, the steps / files used

Activation (agent.adaptive_strategies: auto | off, default auto): with NO measurement of the current model on this
machine when the turn starts, nothing changes; the first turns only measure; "off" never changes anything. The base
verification (tests after the edits, related tests, final check) is never touched: only the extras, only reduced.

Every decision is logged, written in the turn trace ("strategy_budget" event, a task-store decision) and summarised in
the run record, e.g. "best-of-N skipped: est. 380 s > 30% of 900 s left".

Glue: chat_runner start_turn / finish_turn; best_of_n / tree_search / agentless ask loop.strategy_budget, the
verification session heavy_gate.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, speeds, budget, turn. Every name of the old module stays importable from
# here: its imports, then its definitions (re-exports).
import json
import logging
import os
import platform
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from engine.agents.strategy.speed_identity import identity as speed_identity, plain, unplaced

from engine.agents.strategy.strategy_budget.common import (
    AGENTLESS_CONTEXT_TOKENS,
    AGENTLESS_PATCH_TOKENS,
    AGENTLESS_REPRO_TOKENS,
    AGENTLESS_VALIDATION_S,
    DEFAULT_FIRST_PROMPT_TOKENS,
    DEFAULT_OVERHEAD_S,
    DEFAULT_STEP_EVAL_TOKENS,
    DEFAULT_STEP_PROMPT_TOKENS,
    DEFAULT_TURN_STEPS,
    EMA,
    FILE_NAME,
    GENERATION_FILL,
    LABELS,
    LOAD_S,
    MIN_EVAL_TOKENS,
    MIN_PREFILL_TOKENS,
    MIN_SAMPLES,
    MODE_AUTO,
    MODE_OFF,
    NODE_SCORING_S,
    NON_CHANGING_ACTIONS,
    NO_CHANGE_ACTIONS,
    SAVE_EVERY_S,
    SCORING_S,
    SHARE,
    SIMPLE_WORDS,
    _STORES,
    _STORES_LOCK,
    cold_prefill_stats,
    logger,
    mode_of,
)
from engine.agents.strategy.strategy_budget.speeds import (
    SpeedStore,
    Speeds,
    _ema,
    _ram_gb,
    forget_stores,
    machine_key,
    store_for,
)
from engine.agents.strategy.strategy_budget.budget import (
    TurnBudget,
    _CallObserver,
    simple_task,
    split_budget,
)
from engine.agents.strategy.strategy_budget.turn import (
    _gpu_total_mb,
    current_machine,
    finish_turn,
    start_turn,
)


# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "SIMPLE_TURN_STEPS": "common",
    "_MACHINE": "engine.llm.speeds.machine",
    "gate": "turn",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        where = _PATCHED[name]
        return getattr(importlib.import_module(where if "." in where else f"{__name__}.{where}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))
