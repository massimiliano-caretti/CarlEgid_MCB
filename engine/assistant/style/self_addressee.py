"""
The person greeted twice as two people (agent.addressee_fix, off by default). The real case of 2026-10-25
(lfm2.5:24b): the owner wished CarlEgid fun and the answer thanked him and wished a good day "a te, e a <his name>"
-- he IS that name. A deterministic post-process of the final answer of a personal turn: right after
a wish addressed to the person ("a te", "anche a te", "to you", "you too"), "e a <their name>" / "and to <their name>"
is removed; nothing else is touched (their name used to address them, "ciao <name>", stays).

The person's name: the display name of the turn's user, else (the owner at this computer) the "user-name" memory.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

NAME_MEMORY = "user-name"
NAME = re.compile(r"^[A-ZÀ-Ý][\w'’-]{1,30}$")
# Multilingual model-output data: a wish addressed to the person, then "and to <name>" (Italian and English)
TO_YOU = r"(?:anche\s+a\s+te|a\s+te|a\s+voi|to\s+you(?:\s+too)?|you\s+too)"
AND_TO = r"\s*,?\s*(?:e|ed|and)\s+(?:anche\s+|also\s+)?(?:a\s+|to\s+)?"


def enabled(services: SettingsView) -> bool:
    return bool(getattr(getattr(getattr(services, "settings", None), "agent", None), "addressee_fix", False))


def names_of(loop: Any) -> list[str]:
    """The person's own names (display name and its first word, or the "user-name" memory's first word)."""
    from engine.agents.chat.continuity import _names

    names = _names(loop)
    if names:
        return names
    services, context = getattr(loop, "_services", None), getattr(loop, "_ctx", None)
    memory = getattr(services, "long_term_memory", None)
    try:
        found = memory.get_by_name(NAME_MEMORY, getattr(context, "user_id", None)) if memory is not None else None
    except Exception:
        found = None
    first = str((found or {}).get("content") or "").strip().strip(".").split()
    return [first[0]] if first and NAME.match(first[0]) else []


def fix(text: str, names: list[str]) -> str:
    """The answer without "e a <name>" after a wish to the person (unchanged when there is none)."""
    called = "|".join(re.escape(name) for name in sorted({n for n in names if n}, key=len, reverse=True))
    if not called or not text:
        return text
    pattern = re.compile(rf"(\b{TO_YOU}){AND_TO}(?:{called})\b", re.IGNORECASE)
    return pattern.sub(r"\1", text)


async def review(loop: Any, turn: Any, message_id: str) -> str:
    """The loop's hook for a final answer before it is saved: the message id to save it under. Never raises."""
    try:
        from engine.memory.answer_names import personal_turn

        services = getattr(loop, "_services", None)
        if not enabled(services) or not personal_turn(loop):
            return message_id
        text = fix(turn.content or "", names_of(loop))
        if text == (turn.content or ""):
            return message_id
        from engine.agents.loop.answer_rewrite import replace_streamed

        logger.info("The person's own name removed after a wish addressed to them")
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("self_addressee", "the person greeted again by their own name", problem=False)
        return await replace_streamed(loop, turn, message_id, text)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Addressee fix skipped: %s", exc)
        return message_id
