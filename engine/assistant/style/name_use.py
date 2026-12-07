"""
How often an answer says the person's name.

The owner, 2026-11-17: "ogni risposta continua a dire il mio nome: va bene ogni tanto o ad inizio conversazione, ma poi
troppo spesso è noioso e poco naturale". Live chat 00000000 of that afternoon: seven answers in a row opened with
"Alex, ..." (46 of the last 200 answers held the name). The prompt said "Call them by name when it is natural"
(engine/agents/prompts/user_section.py), which a small model reads as "always".

Now the prompt says to use the name sparingly, and the turn note adds one line when one of the last RECENT answers in
this chat already said it: not in this answer. A first answer of a chat, or one after a few without the name, may use it.

    first_name(display_name, memory_index)        the name an answer would say ("" when none is known)
    name_note(conversations, conversation_id, name)   the turn note's line ("" = nothing to say)
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

RECENT = 3                       # the last answers read: the name in any of them -> not in this one
NOTE = ("Their name: you said \"{name}\" in one of your last answers, so do not use it in this one. People say a name "
        "now and then (a greeting, a moment that matters), never in every reply or to open each answer.")


def first_name(display_name: str | None, memory_index: str = "") -> str:
    """The first word of the account's name, else the name the memory index holds."""
    if display_name and display_name.strip():
        return display_name.strip().split()[0]
    from engine.agents.prompts.user_section import owner_name
    return owner_name(memory_index)


def said(name: str, text: str) -> bool:
    return bool(name) and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text or "", re.IGNORECASE) is not None


def name_note(conversations: Any, conversation_id: str | None, name: str) -> str:
    if not name or not conversation_id:
        return ""
    try:
        answers = [text for text, _ in conversations.last_answers(conversation_id, RECENT)]
    except Exception as exc:                              # an extra: the turn never waits on it
        logger.debug("Name use not read: %s", exc)
        return ""
    return NOTE.format(name=name) if any(said(name, answer) for answer in answers) else ""


__all__ = ["NOTE", "RECENT", "first_name", "name_note", "said"]
