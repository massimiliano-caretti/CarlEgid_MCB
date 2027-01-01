"""
Optional model refinement of the decisions record (agent.compaction_structured: "deterministic+model"; the default
"deterministic" never calls a model here).

The record by rules (decisions.py) is exact but verbose: the person's lines word for word, the cause lines as written. With
the setting, after a turn whose NEXT cut will fold messages (post_turn._update_summary), the auxiliary model rewrites that
record into a compact "Why" list: one line per decision with its reason. When the record of the cut is the one refined,
decisions.for_summary uses the list instead; otherwise (not ready, failed, a restart in between) the record by rules.

Never inside a turn and never at the cost of the chat's cache (D86): the call runs only through the residency policy's
run_aux (engine/llm/residency/aux_jobs.py) as a standalone side call: on a model that holds an active chat's cache it waits
until the chat is quiet, it never makes Ollama evict the loaded model (the resident one is used instead, with its own
context), and a new turn on that model stops it (yields: it runs again later). Without a residency policy nothing runs.
The answer is checked like the summary (engine/memory/summary_check.py: every file, date, number and name must be in the
record), cleaned of reasoning, capped to the record's own size and its secrets redacted; anything else keeps the record.
"""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from typing import Any

from engine.core.service_views import ModelAccess
from engine.llm.context.context_builder import estimate_text_tokens

logger = logging.getLogger(__name__)

MODE = "deterministic+model"
WHY_TITLE = ("### Why: the decisions of the earlier part of this coding session and their reasons (condensed from the "
             "messages; when the summary above differs or is silent, these are right)")
WHY_PROMPT = """Rewrite the decisions below into a compact WHY list for a coding assistant that will continue this session.
One line per decision, each starting with "- ": what was decided, asked or given up, and WHY (the user's constraint, the
root cause, the failure). Keep the user's constraints and the root causes with their file paths and line numbers exactly;
merge duplicates; drop nothing that constrains the next steps. Do not add anything that is not below.
Answer ONLY with the list.

DECISIONS:
{record}"""
REPLY_TOKENS = 400
MIN_LINES = 1
MAX_TRACKED = 256

# (chat, digest of the record) -> the checked Why list
_refined: "OrderedDict[tuple[str, str], str]" = OrderedDict()


# --------------------------------------------------------------------------- #
# Setting and lookup (the lookup is all the turn ever does: no model call there)
# --------------------------------------------------------------------------- #

def wanted(settings: Any) -> bool:
    value = getattr(getattr(settings, "agent", None), "compaction_structured", "")
    return str(value or "").strip().lower() == MODE


def refined(conversation_id: str, record_text: str) -> str:
    """The Why list written for exactly this record ("" = none)."""
    from engine.agents.virtual_context.decisions import digest

    return _refined.get((conversation_id, digest(record_text)), "")


def remember(conversation_id: str, record_text: str, why: str) -> None:
    from engine.agents.virtual_context.decisions import digest

    _refined[(conversation_id, digest(record_text))] = why
    _refined.move_to_end((conversation_id, digest(record_text)))
    while len(_refined) > MAX_TRACKED:
        _refined.popitem(last=False)


def forget() -> None:
    _refined.clear()


# --------------------------------------------------------------------------- #
# The side call (post-turn background only)
# --------------------------------------------------------------------------- #

def checked_why(answer: str, record_text: str) -> str:
    """The model's answer as a Why list, or "" when it is unusable (no list line, longer than the record)."""
    from engine.agents.virtual_context.decisions import _redacted
    from engine.memory.short_term_memory import without_reasoning
    from engine.memory.summary_check import checked_summary, source_of

    text = checked_summary(without_reasoning(answer), source_of([record_text]))
    items = [line.rstrip() for line in text.splitlines() if line.strip().startswith("- ")]
    if len(items) < MIN_LINES:
        return ""
    why = "\n".join([WHY_TITLE, *items])
    if estimate_text_tokens(why) > estimate_text_tokens(record_text):
        return ""                                     # not shorter than the record: the record stays
    return _redacted(why)


async def refine(services: ModelAccess, conversation_id: str, will_drop: list[dict], main_model: str | None) -> bool:
    """
    Writes the Why list of the record of `will_drop` (the part the next cut folds) when the residency policy lets a side
    call run; True when one was remembered. Never raises (a help only).
    """
    from engine.agents.virtual_context import decisions

    residency = getattr(services, "residency", None)
    if residency is None or not wanted(services.settings) or not will_drop:
        return False
    record_text = decisions.record(will_drop)
    if not record_text or refined(conversation_id, record_text):
        return False
    prompt = WHY_PROMPT.format(record=record_text)
    aux = services.settings.memory.summary_model

    async def run(choice) -> str:
        num_ctx = int((choice.options or {}).get("num_ctx") or 0)
        if num_ctx and estimate_text_tokens(prompt) + REPLY_TOKENS + 64 > num_ctx:
            return ""                                 # never more than the context the call really has
        options = {**(choice.options or {}), "num_predict": REPLY_TOKENS}
        reply = await services.ollama.chat(choice.model, [{"role": "user", "content": prompt}], think=False,
                                           options=options)
        return str((reply or {}).get("content") or "")

    try:
        answer = await residency.run_aux(aux, run, main_model=main_model, yields=True)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.info("Decisions refinement of %s not written: %s", conversation_id, exc)
        return False
    why = checked_why(answer or "", record_text)
    if not why:
        return False
    remember(conversation_id, record_text, why)
    logger.info("Decisions of %s condensed into a Why list (%d -> %d characters)", conversation_id, len(record_text),
                len(why))
    return True
