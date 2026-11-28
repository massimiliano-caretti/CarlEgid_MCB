"""The time budget's modes and limits."""

from __future__ import annotations

from typing import Any

from engine.llm.speeds.constants import (  # noqa: F401  (the measuring constants moved down: same objects)
    AGENTLESS_CONTEXT_TOKENS, AGENTLESS_PATCH_TOKENS, AGENTLESS_REPRO_TOKENS, AGENTLESS_VALIDATION_S,
    DEFAULT_FIRST_PROMPT_TOKENS, DEFAULT_OVERHEAD_S, DEFAULT_STEP_EVAL_TOKENS, DEFAULT_STEP_PROMPT_TOKENS,
    DEFAULT_TURN_STEPS, EMA, FILE_NAME, GENERATION_FILL, LOAD_S, MIN_EVAL_TOKENS, MIN_PREFILL_TOKENS, MIN_SAMPLES,
    SAVE_EVERY_S, _STORES, _STORES_LOCK, logger)
from engine.llm.speeds.machine import _MACHINE, cold_prefill_stats  # noqa: F401

MODE_AUTO, MODE_OFF = "auto", "off"
SHARE = 0.30                       # an extra strategy may use at most this share of the time left in the turn
SCORING_S = 30.0                   # tests + lint + judge of one best-of-N attempt
NODE_SCORING_S = 20.0              # tests + lint of a tree-search node (tree_search.SCORING_OVERHEAD_S)
# Simple task: a short, single-file request without large / wide changes, or a turn that needed little
SIMPLE_WORDS = 40
SIMPLE_TURN_STEPS = 4
NO_CHANGE_ACTIONS = ("answer", "explain", "research", "plan")
LABELS = {"best_of_n": "best-of-N", "tree_search": "tree search", "agentless": "safe mode", "arena": "arena",
          "mutation": "mutation testing", "full_suite": "full test suite (thorough)", "fix_round": "review fix round"}


def mode_of(settings: Any) -> str:
    value = getattr(settings, "adaptive_strategies", MODE_AUTO)
    if value is False:
        return MODE_OFF                    # YAML reads an unquoted `off` as False
    text = str(value or MODE_AUTO).strip().lower()
    return MODE_OFF if text in (MODE_OFF, "false", "no", "0") else MODE_AUTO


NON_CHANGING_ACTIONS = NO_CHANGE_ACTIONS             # former name of the same list


# --------------------------------------------------------------------------- #
# Glue
# --------------------------------------------------------------------------- #

