"""
"Written for" in a chat turn (SG-10, agent.written_for, on): the detection of the turn (detect.py) and its one turn
note, fixed with the turn note at the first request (prompt cache: nothing is added to an earlier message).

  for_turn(settings, request, turn, conversations, conversation_id)   WrittenFor | None (None: nothing is added)
  note(found)                                                         the turn note (about 90 tokens)

Never in a plan turn, an autonomous turn (nobody to correct the line) or a restricted one.
"""

from __future__ import annotations

import logging
from typing import Any

from engine.agents.intent.written_for.detect import WrittenFor, detect
from engine.agents.intent.written_for.line import line

logger = logging.getLogger(__name__)

NEW = ("[Written for] This request makes {kind} for other people. Its audience: {who}. Fit length, terms and detail "
       "to them. Begin your message (outside the piece) with one line in the person's language, \"{line}\", naming the "
       "audience you chose, so the person can correct it. Never put that line inside the piece, a file, an email or "
       "an AppliCE.")
NAMED = "\"{audience}\" (the request names it)"
UNNAMED = "not named: choose the most likely from the request (else \"{default}\")"
SLOT = "\x00"                          # where the example line shows the audience slot
CORRECTION = ("[Written for] The person corrects the audience of the piece in your previous answer: it is for "
              "\"{audience}\". Rewrite that piece for them (length, terms, detail) and begin your message (outside "
              "the piece) with the line \"{line}\". This holds for this piece and its revisions only.")
STANDING = (" They want it to last: CarlEgid offers to save it as a rule after your answer; do not save it yourself "
            "and do not mention it.")
REVISION = ("[Written for] This changes the piece of your previous answer, written for \"{audience}\": keep that "
            "audience and begin your message again with the line \"{line}\" (outside the piece).")


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "written_for", True))


def _previous_answer(conversations: Any, conversation_id: str):
    """The previous answer's text, read when asked (the turn's snapshot: engine/storage/conversation_store)."""
    def read() -> str:
        from engine.storage.conversation_store.turn_snapshot import chat_messages

        try:
            messages = chat_messages(conversations, conversation_id)
        except Exception:                                 # no chat read: no previous piece
            return ""
        answers = [m for m in messages if m.get("role") == "assistant" and str(m.get("content") or "").strip()]
        return str(answers[-1].get("content") or "") if answers else ""

    return read


def for_turn(settings: Any, request: Any, turn: Any, conversations: Any, conversation_id: str) -> WrittenFor | None:
    """The piece for others this turn makes (None: none, or off / a plan, autonomous or restricted turn)."""
    if (not enabled(settings) or getattr(turn, "plan_turn", False) or getattr(request, "autonomous", False)
            or getattr(request, "restricted", False)):
        return None
    text = str(getattr(turn, "user_text", "") or "")
    try:
        from engine.agents.loop.language_check import spoken
        from engine.memory.correction_learner import clean_user_text

        interface = str(getattr(request, "language", "") or "")
        return detect(clean_user_text(text), lambda own: spoken(own, interface),
                      _previous_answer(conversations, conversation_id) if conversation_id else None)
    except Exception as exc:                              # a help: never breaks the turn
        logger.warning("Written-for check failed: %s", exc)
        return None


def note(found: WrittenFor | None) -> str:
    """The turn note of a piece for others ("" = none)."""
    if found is None:
        return ""
    shown = line(found.shown, found.language)
    if found.mode == "correction":
        return CORRECTION.format(audience=found.audience, line=shown) + (STANDING if found.standing else "")
    if found.mode == "revision":
        return REVISION.format(audience=found.audience, line=shown)
    who = NAMED.format(audience=found.audience) if found.audience else UNNAMED.format(default=found.default)
    example = shown if found.audience else line(SLOT, found.language).replace(SLOT, "<audience>")
    return NEW.format(kind=found.kind or "a piece", who=who, line=example)


__all__ = ["enabled", "for_turn", "note"]
