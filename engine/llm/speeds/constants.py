"""Thresholds of the speed measurements and the conservative step profile used until past turns teach the real one."""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.llm.speeds.store import SpeedStore

logger = logging.getLogger("engine.agents.strategy.strategy_budget")   # the same log name as before the move

FILE_NAME = "strategy_speeds.json"
MIN_SAMPLES = 3                    # calls with both speeds measured before the estimator acts
MIN_PREFILL_TOKENS = 64            # shorter prompts (mostly cached) say nothing about the prefill speed
MIN_EVAL_TOKENS = 16
EMA = 0.3                          # weight of a new measurement in the moving averages
LOAD_S = 0.25                      # a load_duration above this is a real load (engine/llm/residency/prefill_cache.py)
SAVE_EVERY_S = 30.0
# Conservative defaults of the per-turn profile until past turns teach the real ones
DEFAULT_STEP_PROMPT_TOKENS = 2000  # new prompt tokens read per step (after the prefix cache)
DEFAULT_STEP_EVAL_TOKENS = 300     # tokens written per step
DEFAULT_FIRST_PROMPT_TOKENS = 8000 # the whole first prompt (a new attempt starts cold)
DEFAULT_OVERHEAD_S = 8.0           # non-model seconds per step (tools, tests, verification)
DEFAULT_TURN_STEPS = 12            # steps of a coding turn
# Agentless safe mode (engine/coding/strategies/agentless.py): context, outputs, validation of one patch
AGENTLESS_CONTEXT_TOKENS = 6000
AGENTLESS_REPRO_TOKENS = 900
AGENTLESS_PATCH_TOKENS = 1400
AGENTLESS_VALIDATION_S = 20.0
GENERATION_FILL = 0.7              # share of the output limit a sample typically writes

_STORES: dict[str, "SpeedStore"] = {}
_STORES_LOCK = threading.Lock()
