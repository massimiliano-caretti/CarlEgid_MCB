"""
Learning from the user's corrections (curated: not every piece of feedback becomes a permanent rule).

After every turn the user's message is checked (no model call) for:

  - EXPLICIT durable instructions: "from now on...", "next time...", "always/never use...", "stop doing...",
    "remember that/to...", "d'ora in poi", "ricordati di", "non fare mai", and the equivalents in the nine
    interface languages;
  - IMPLICIT corrections: "no, not like that" / "that's wrong" / "don't use X" WITHOUT a durable marker, the user
    asks to undo/revert what the assistant did, restored the files to an earlier checkpoint since the last turn, or
    discarded the plan the assistant proposed.

  strong explicit marker  -> a provisional rule (the user's own sentence) is saved AT ONCE and the interface
                             shows "Learned: ..." with Undo; the model then rewrites it in the background
  other explicit ones     -> ("remember that...") only in the background: the model decides whether it is a lasting
                             rule and saves it; the notice is shown at the end of the next turn
  implicit corrections    -> a PROPOSAL ("Make this a rule? ...", Save / Edit / Dismiss: memory/proposals.py), saved
                             only when the user confirms it; proposals expire. The card is shown at once when the
                             user's words carry the rule, otherwise once the model has worded it (next turn's answer
                             and the memory panel). memory.implicit_corrections = off disables proposals.

A rule becomes a "feedback" long-term memory (the rule, "Why:" from the context and "How to apply:"), merged with an
existing feedback memory when it says the same thing (embedding similarity), for the user and, when it is about the
open project only, marked with that project. Its content records the origin: explicit (said by the user) or
confirmed (a proposal the user accepted).

The model call goes through the residency policy (engine/llm/residency/residency.py): it never evicts the loaded model
and on a machine where the models do not fit together it waits until CarlEgid is idle.

Feedback memories are part of the long-term memory index that is in every prompt (description = the rule),
so a rule learned in one chat applies from the first turn of every new chat.

A files restore since the last turn on an open project also proposes an "Incidents" entry for the project's
engineering knowledge (engine/coding/turn/project_knowledge.py), again only written when the user confirms it.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, rules, signals, learner, proposals. Every name of the old module stays
# importable from here: its imports, then its definitions (re-exports).
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from engine.core import stream_events

if TYPE_CHECKING:
    from engine.app.container import EngineServices

from engine.memory.correction_learner.common import (
    CORRECTION_LEAD,
    CORRECTION_MARKERS,
    DURABLE_WEAK_MARKERS,
    LEAD_IN,
    LEARNED_MARK,
    LEARN_PROMPT,
    MAX_PENDING_NOTICES,
    MAX_RULE_CHARS,
    MERGE_SIMILARITY,
    MIN_PROPOSAL_WORDS,
    ORIGIN_CONFIRMED,
    ORIGIN_EXPLICIT,
    ORIGIN_PATTERN,
    RULE_MARKERS,
    STATED_RULE,
    STRONG_MARKERS,
    UNDO_MARKERS,
    WEAK_MARKERS,
    logger,
)
from engine.memory.correction_learner.rules import (
    EVENT_TYPE,
    LearnedRule,
    feedback_content,
    find_similar_feedback,
    parse_rule,
    rule_origin,
    save_feedback,
)
from engine.memory.correction_learner.signals import (
    CorrectionSignal,
    _sentences,
    clean_user_text,
    detect_correction,
    heuristic_rule,
    is_greeting,
    proposal_text,
)
from engine.memory.correction_learner.learner import (
    CorrectionLearner,
    PROPOSAL_NOTICE,
    _Job,
    _previous_assistant,
    _similar_rules_text,
    implicit_mode,
)
from engine.memory.correction_learner.proposals import (
    ProposalError,
    confirm_rule_proposal,
    dismiss_proposal,
)
