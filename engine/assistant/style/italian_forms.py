"""
The Italian form repairs of a finished answer, made in place by code (agent.italian_forms_fix, off by default): no
model is called and nothing is asked again.

In the order they run: a form that does not exist (misforms.fix), "Ho ragione" that opens a sentence to the user who
is right ("Hai ragione"), an article that does not fit its word (article_forms.fix), the robot emoji
(misforms.without_robot), thanks for a correction nobody made (misforms.unasked_thanks), a greeting of another part of
the day (greetings.fix), a capital letter inside a sentence (mid_capitals.fix).

Only in a personal conversation turn: the main loop streamed to the user, not coding, plan or a delegated run
(answer_names.personal_turn), not a network user's turn (restricted) and not an unattended callback. Quotes and code
stay as they are. Never raises: a failure delivers the answer as it was.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

PROTECTED = re.compile(r"```.*?```|`[^`\n]*`|\"[^\"\n]*\"|“[^”\n]*”|«[^»\n]*»", re.DOTALL)
# "Ho ragione" opening a sentence before a comma, a name or "tu" means "Hai ragione" (a frequent slip of small
# models); "ho ragione di credere" (a reason to believe) is never touched
YOU_ARE_RIGHT = re.compile(r"(?:(?<=^)|(?<=[.!?:]\s)|(?<=\n))Ho ragione(?=\s*(?:,|!|\.|;|tu\b|[A-ZÀ-Ý][a-zà-ÿ]+\b))",
                           re.MULTILINE)


def enabled(services: SettingsView | None) -> bool:
    return bool(getattr(getattr(getattr(services, "settings", None), "agent", None), "italian_forms_fix", False))


def applies(loop: Any) -> bool:
    """A personal conversation turn (see the module docstring)."""
    from engine.memory.answer_names import personal_turn

    context = getattr(loop, "_ctx", None)
    if not personal_turn(loop) or getattr(context, "restricted", False):
        return False
    return getattr(context, "interactive", True) or getattr(context, "learn", True)


def you_are_right(text: str) -> str:
    spans = [match.span() for match in PROTECTED.finditer(text)]
    return YOU_ARE_RIGHT.sub(lambda match: match.group(0) if any(start <= match.start() < end for start, end in spans)
                             else "Hai ragione", text)


def fix(text: str, request: str = "", previous: str = "") -> str:
    """The text with every repair made. `request`: the user's message; `previous`: the answer before this one."""
    if not text:
        return text
    from engine.assistant.style import article_forms, greetings, mid_capitals, misforms

    text = misforms.without_robot(article_forms.fix(you_are_right(misforms.fix(text)), request))
    return mid_capitals.fix(greetings.fix(misforms.unasked_thanks(text, request, previous)))


async def review(loop: Any, turn: Any, message_id: str) -> str:
    """The loop's hook for a final answer before it is saved: the message id to save it under."""
    try:
        if not enabled(getattr(loop, "_services", None)) or not applies(loop):
            return message_id
        from engine.agents.loop.harness_announced import request_of

        text = fix(turn.content or "", request_of(loop), str(getattr(loop, "_previous_answer", "") or ""))
        if text == (turn.content or ""):
            return message_id
        from engine.agents.loop.answer_rewrite import replace_streamed

        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("italian_forms", "Italian forms repaired", problem=False)
        return await replace_streamed(loop, turn, message_id, text)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Italian form repairs skipped: %s", exc)
        return message_id


__all__ = ["applies", "enabled", "fix", "review", "you_are_right"]
