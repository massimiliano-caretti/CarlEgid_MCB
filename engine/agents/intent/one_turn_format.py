"""
One-turn reply formats (launch report point 4; T54 S1, docs/research/2026-12-01-t54-client-matrix.md): a fixed format
asked in an EARLIER message ("reply only with OK", "rispondi solo con OK") belongs to its own turn. A small model kept
following it in later turns (3 runs of 4 on qwen3.5:4b), although the history it received was right. When this turn's
message does not ask a fixed format itself, the turn note says that the earlier one has expired.

  agent.one_turn_format_note   off until the T54 matrix is run again with it (eval/off_status.yaml)

Never for an instruction meant to last ("from now on", "always", "d'ora in poi", "sempre"...), never in an autonomous
turn, only the last RECENT messages of the user are read (the turn's read-only snapshot, no copy of the chat).
"""

from __future__ import annotations

import re
from typing import Any

from engine.storage.conversation_store.turn_snapshot import chat_messages

RECENT = 6
FIXED_FORMAT = re.compile(
    r"\b(?:reply|answer|respond|say|write|output)\s+(?:me\s+)?(?:only|just|nothing\s+but|exactly)\b"
    r"|\b(?:only|just)\s+(?:reply|answer|respond|say|write)\b"
    r"|\b(?:rispondi|rispondimi|scrivi|dimmi|di')\s+(?:solo|soltanto|solamente|unicamente|esattamente)\b"
    r"|\b(?:solo|soltanto)\s+(?:rispondi|scrivi)\b",
    re.IGNORECASE)
LASTING = re.compile(
    r"\b(?:from\s+now\s+on|always|every\s+(?:reply|answer|time)|for\s+the\s+rest|until\s+i\s+say|in\s+every\s+answer"
    r"|d'?ora\s+in\s+poi|da\s+(?:ora|adesso)\s+in\s+poi|sempre|ogni\s+(?:volta|risposta)|fino\s+a\s+(?:che|quando)"
    r"|in\s+tutte\s+le\s+risposte)\b",
    re.IGNORECASE)
NOTE = ("[Earlier reply format] An earlier message of this chat asked for a fixed reply (for example \"reply only with "
        "OK\"). That applied to its own turn only: answer THIS message in full, as it asks.")


def fixed_format(text: str) -> bool:
    """A message that asks a fixed reply for its own turn (not one meant to last)."""
    return bool(FIXED_FORMAT.search(text or "")) and not LASTING.search(text or "")


def note(settings: Any, request: Any, user_text: str, conversations: Any, conversation_id: str) -> str:
    """NOTE when an earlier message of the user asked a one-turn format and this one does not ("" otherwise)."""
    agent = getattr(settings, "agent", None)
    if getattr(agent, "one_turn_format_note", False) is not True or getattr(request, "autonomous", False):
        return ""
    if not conversation_id or conversations is None or FIXED_FORMAT.search(user_text or ""):
        return ""
    try:
        messages = chat_messages(conversations, conversation_id)
    except Exception:                                     # no chat read: no note
        return ""
    earlier = [str(m.get("content") or "") for m in messages if m.get("role") == "user"]
    if earlier and earlier[-1].strip() == (user_text or "").strip():
        earlier = earlier[:-1]                            # this turn's own message, already stored
    if any(LASTING.search(text) and FIXED_FORMAT.search(text) for text in earlier[-RECENT:]):
        return ""                                         # a lasting format: the user wants it kept
    return NOTE if any(fixed_format(text) for text in earlier[-RECENT:]) else ""


__all__ = ["NOTE", "fixed_format", "note"]
