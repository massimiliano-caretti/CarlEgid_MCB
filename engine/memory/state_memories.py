"""
Memories of a passing state of the user: an old one is never told as today's.

  for_turn   a request that asks how CarlEgid is (ASKS_ASSISTANT) does not recall the user's sleep, tiredness, mood or
             body. "ho dormito male" is about the user: the memories stay
  stale      kept in any other turn, such a memory older than STALE_DAYS says so in its label (prompts.memory_label)
"""

from __future__ import annotations

import re
from datetime import date

STALE_DAYS = 3
# Multilingual data: passing states and the body
STATE = re.compile(r"(?<!\w)(?:sleep\w*|slept|insomni\w*|tired\w*|fatigue\w*|exhaust\w*|mood|stress\w*|health|pain|"
                   r"body|dorm\w*|sonn[oi]|stanc\w*|umore|salute|dolor\w*|corpo)(?!\w)", re.IGNORECASE)
USER_SPEAKS = re.compile(r"(?<!\w)(?:ho dormito|dormo|ho sonno|mi sono svegliat\w*|sono stanc\w*|mi sento|sto male|"
                       r"il mio sonno|i slept|i sleep|did i sleep|i'm tired|i am tired|i feel|my sleep)(?!\w)",
                       re.IGNORECASE)
# Multilingual data: a request about how the assistant is
ASKS_ASSISTANT = re.compile(r"\b(?:dorm\w*|sonn\w*|riposat\w*|svegli\w*|stanott\w*|nottata|slept|sleep\w*|asleep|rested|woke|"
                      r"wake|waking|last night|sogn\w*|sogno|incub\w*|dream\w*|nightmare\w*|come stai|come va|"
                      r"come ti senti|come sei|tutto bene|com'è andata|come è andata|how are you|how do you feel|"
                      r"how are you feeling|how have you been|how did it go|how was your)\b", re.IGNORECASE)


def asks_assistant(message: str) -> bool:
    """The request asks how CarlEgid is, not about the user's own state."""
    return not USER_SPEAKS.search(message or "") and ASKS_ASSISTANT.search(message or "") is not None


def about_state(memory: dict) -> bool:
    text = f"{memory.get('name')} {memory.get('description')}"
    return memory.get("type") == "user" and STATE.search(text) is not None


def stale(memory: dict, today: date) -> bool:
    """A state of the user's from more than STALE_DAYS ago."""
    try:
        saved = date.fromisoformat(str(memory.get("updated_at") or memory.get("created_at") or "")[:10])
    except ValueError:
        return False
    return (today - saved).days > STALE_DAYS and about_state(memory)


def for_turn(memories: list[dict], message: str) -> list[dict]:
    """The memories of a turn, without the user's states when the request addresses CarlEgid."""
    if not memories or not asks_assistant(message):
        return memories
    return [memory for memory in memories if not about_state(memory)]


__all__ = ["ASKS_ASSISTANT", "USER_SPEAKS", "STALE_DAYS", "about_state", "asks_assistant", "for_turn", "stale"]
