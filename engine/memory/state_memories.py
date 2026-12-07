"""
Memories of a passing state, about the user (live 2026-11-01: "ciao come va hai dormito?", asked of CarlEgid, got "Hai
dormito poco e con intrusi pensieri" from user-sleep-pattern-2026-10-18: a memory of his, two weeks old, told as today's
and as the answer to a question about CarlEgid).

  for_turn   a request addressing CarlEgid (ASKS_HER: its sleep, dreams, how it is) does not recall his sleep,
             tiredness, mood or body. "ho dormito male" is about him: the memories stay
  stale      kept in any other turn, such a memory older than STALE_DAYS says so in its label (prompts.memory_label)
"""

from __future__ import annotations

import re
from datetime import date

STALE_DAYS = 3
# Multilingual data: passing states and the body
STATE = re.compile(r"(?<!\w)(?:sleep\w*|slept|insomni\w*|tired\w*|fatigue\w*|exhaust\w*|mood|stress\w*|health|pain|"
                   r"body|dorm\w*|sonn[oi]|stanc\w*|umore|salute|dolor\w*|corpo)(?!\w)", re.IGNORECASE)
HE_SPEAKS = re.compile(r"(?<!\w)(?:ho dormito|dormo|ho sonno|mi sono svegliat\w*|sono stanc\w*|mi sento|sto male|"
                       r"il mio sonno|i slept|i sleep|did i sleep|i'm tired|i am tired|i feel|my sleep)(?!\w)",
                       re.IGNORECASE)
# Multilingual data: a request about the assistant's sleep, dreams or how it is
ASKS_HER = re.compile(r"\b(?:dorm\w*|sonn\w*|riposat\w*|svegli\w*|stanott\w*|nottata|slept|sleep\w*|asleep|rested|woke|"
                      r"wake|waking|last night|sogn\w*|sogno|incub\w*|dream\w*|nightmare\w*|come stai|come va|"
                      r"come ti senti|come sei|tutto bene|com'è andata|come è andata|how are you|how do you feel|"
                      r"how are you feeling|how have you been|how did it go|how was your)\b", re.IGNORECASE)


def addresses_her(message: str) -> bool:
    """The request asks how SHE is, not about his own state."""
    return not HE_SPEAKS.search(message or "") and ASKS_HER.search(message or "") is not None


def about_his_state(memory: dict) -> bool:
    text = f"{memory.get('name')} {memory.get('description')}"
    return memory.get("type") == "user" and STATE.search(text) is not None


def stale(memory: dict, today: date) -> bool:
    """A state of his from more than STALE_DAYS ago."""
    try:
        saved = date.fromisoformat(str(memory.get("updated_at") or memory.get("created_at") or "")[:10])
    except ValueError:
        return False
    return (today - saved).days > STALE_DAYS and about_his_state(memory)


def for_turn(memories: list[dict], message: str) -> list[dict]:
    """The memories of a turn, without his states when the request addresses CarlEgid."""
    if not memories or not addresses_her(message):
        return memories
    return [memory for memory in memories if not about_his_state(memory)]


__all__ = ["ASKS_HER", "HE_SPEAKS", "STALE_DAYS", "about_his_state", "addresses_her", "for_turn", "stale"]
