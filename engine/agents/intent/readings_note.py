"""
The standing line of two readings in a turn note (engine/agents/intent/readings.py; off until the A/B): the turns
where no side question runs leave the noticing to the main step itself, so the line costs no call.

  agent.readings              a work turn: WORK_LINE; not in a long coding request, whose side question already asks
                              for a READING line (requirements.py)

Never in an autonomous turn (automation, benchmark: nobody to answer), never for a message of fewer than MIN_WORDS
words ("ok", "grazie" have no two readings).
"""

from __future__ import annotations

from typing import Any

MIN_WORDS = 3

WORK_LINE = ("[Two readings] Only if a phrase here has two readings that would change the result: act on the likelier "
             "and end with one line in the user's language (\"I took X because ...; if you meant Y, tell me and I'll "
             "change it\"); if a wrong pick is costly or irreversible (deleting, sending outside, much wasted work), "
             "ask one short question with both instead. A clear request: neither.")


def _on(section: Any, name: str) -> bool:
    return getattr(section, name, False) is True


def note(settings: Any, request: Any, turn: Any, conversations: Any = None, conversation_id: str = "") -> str:
    """The standing line of this turn ("" = none; see the module docstring)."""
    text = str(getattr(turn, "user_text", "") or getattr(request, "message", "") or "")
    if getattr(request, "autonomous", False) or len(text.split()) < MIN_WORDS:
        return ""
    if not _on(getattr(settings, "agent", None), "readings"):
        return ""
    if getattr(turn, "coding_task", False):
        from engine.agents.modes.requirements import is_short
        if not is_short(text):                          # the side question asks for the READING line itself
            return ""
    return WORK_LINE


__all__ = ["WORK_LINE", "note"]
