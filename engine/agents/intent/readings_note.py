"""
The standing line of two readings in a turn note (engine/agents/intent/readings.py; both switches off until the
A/B): the turns where no side question runs leave the noticing to the main step itself, so the line costs no call.

  agent.readings              a work turn (CarlEgid with no person speaking): WORK_LINE; not in a long coding
                              request, whose side question already asks for a READING line (requirements.py)
  personality.readings_chat   a person answering her user (the turn has her self note): CHAT_LINE, in her voice, and
                              rarely: only for a message that asks or requests something, and never when one of her
                              last CHAT_GAP answers already said how she took a message (readings.stated)

Never in an autonomous turn (automation, benchmark: nobody to answer), never for a message of fewer than MIN_WORDS
words ("ok", "grazie" have no two readings).
"""

from __future__ import annotations

import re
from typing import Any

from engine.agents.intent.readings import stated
from engine.storage.conversation_store.turn_snapshot import chat_messages

MIN_WORDS = 3
CHAT_GAP = 6
REQUESTING = re.compile(r"\?|\b(?:puoi|potresti|vorrei|voglio|fammi|dimmi|aiutami|mi\s+serve|ti\s+va|facciamo|"
                        r"can\s+you|could\s+you|would\s+you|please|i\s+want|i'?d\s+like|let'?s|help\s+me)\b"
                        r"|^\s*(?:fai|scrivi|manda|prepara|cerca|trova|cancella|elimina|togli|metti|apri|chiudi|"
                        r"blocca|sposta|organizza|prenota|ricorda\w*|consiglia\w*|suggerisci\w*|spiega\w*|"
                        r"racconta\w*|write|send|make|find|delete|remove|open|close|block|move|book|remind|"
                        r"recommend|suggest|tell|explain)\b",
                        re.IGNORECASE)

WORK_LINE = ("[Two readings] Only if a phrase here has two readings that would change the result: act on the likelier "
             "and end with one line in the user's language (\"I took X because ...; if you meant Y, tell me and I'll "
             "change it\"); if a wrong pick is costly or irreversible (deleting, sending outside, much wasted work), "
             "ask one short question with both instead. A clear request: neither.")
CHAT_LINE = ("[Two readings] Only if their message can be taken two ways that would change your answer: answer the "
             "likelier and close with one short line of yours (\"Ho pensato che intendessi ...; se intendevi ..., "
             "dimmelo\"); if a wrong guess would cost them something (deleting, sending a message), ask first, in one "
             "short question. A clear message: neither.")


def _on(section: Any, name: str) -> bool:
    return getattr(section, name, False) is True


def _recently_stated(conversations: Any, conversation_id: str) -> bool:
    try:
        messages = chat_messages(conversations, conversation_id) if conversations is not None and conversation_id else []
    except Exception:                                   # no chat read: as if nothing was said
        return False
    answers = [m.get("content") or "" for m in messages if m.get("role") == "assistant"][-CHAT_GAP:]
    return any(stated(str(answer)) for answer in answers)


def note(settings: Any, request: Any, turn: Any, conversations: Any = None, conversation_id: str = "") -> str:
    """The standing line of this turn ("" = none; see the module docstring)."""
    text = str(getattr(turn, "user_text", "") or getattr(request, "message", "") or "")
    if getattr(request, "autonomous", False) or len(text.split()) < MIN_WORDS:
        return ""
    if getattr(turn, "self_note", ""):
        if not _on(getattr(settings, "personality", None), "readings_chat") or not REQUESTING.search(text):
            return ""
        return "" if _recently_stated(conversations, conversation_id) else CHAT_LINE
    if not _on(getattr(settings, "agent", None), "readings"):
        return ""
    if getattr(turn, "coding_task", False):
        from engine.agents.modes.requirements import is_short
        if not is_short(text):                          # the side question asks for the READING line itself
            return ""
    return WORK_LINE


__all__ = ["CHAT_LINE", "WORK_LINE", "note"]
