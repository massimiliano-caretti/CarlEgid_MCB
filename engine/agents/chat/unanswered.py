"""
A message of the person that no answer ever reached, carried into the next personal turn's note.

Live 2026-11-24 00:20-00:32 (the owner's chat in the main person's space, on the model he picked): his 00:19 message
was answered, the answer held non-words and was withdrawn for its one rewrite, and his goodnight at 00:32 interrupted
the rewrite: nothing was saved, and the next answer, with both messages in its history, answered only the goodnight.
The history alone does not say that an answer was lost; the note does.

  for_turn(store, conversation_id, message)   in a personal turn: the person's messages since her last answer other
      than this one (store.last_turns, a few rows), quoted; "" when there are none. Each is to be answered in this
      reply too, together with the latest. The model the person picked for the chat is never changed here.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

ROWS = 8
MAX_QUOTE = 200
NOTE = ("[System note] Your answer to an earlier message of the person never reached them (it was interrupted before "
        "it was shown): answer it too, in this same reply, together with their latest message. Unanswered: {quotes}")


def unanswered(rows: list[tuple[str, str]], message: str) -> list[str]:
    """The person's messages after her last answer (rows: (role, text), oldest first), this one left out."""
    from engine.assistant.language.latest_turn import plain

    his: list[str] = []
    for role, text in reversed(rows):
        if role != "user":
            if (text or "").strip():
                break
            continue
        his.append(plain(text))
    current = plain(message)
    return [text for text in reversed(his) if text and text != current]


def _quoted(text: str) -> str:
    words = " ".join(text.split())
    return "\"" + (words if len(words) <= MAX_QUOTE else words[:MAX_QUOTE].rsplit(" ", 1)[0] + "...") + "\""


def for_turn(store: Any, conversation_id: str | None, message: str) -> str:
    """The note of the messages left unanswered ("" without a store, or when every message has its answer)."""
    if store is None or not conversation_id or not callable(getattr(store, "last_turns", None)):
        return ""
    try:
        earlier = unanswered(store.last_turns(conversation_id, ROWS), message)
    except Exception as exc:                             # a help: never breaks the turn
        logger.warning("Unanswered messages not read: %s", exc)
        return ""
    if not earlier:
        return ""
    logger.info("Unanswered messages of the person carried into the turn: %d", len(earlier))
    return NOTE.format(quotes="; ".join(_quoted(text) for text in earlier))


__all__ = ["NOTE", "for_turn", "unanswered"]
