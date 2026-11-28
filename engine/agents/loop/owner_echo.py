"""
The owner's own sentence given back with its pronouns unchanged (agent.answer_owner_echo_check).

Live 2026-10-28: he told her he was glad she had a friend to spend her free time with; she answered with the same
sentence turned at him ("I am glad YOU have a friend to spend your free time with"): his words, spoken at him. Live
2026-10-27 (10395): "Bene carlegid, mi fa piacere che tu sia soddisfatta": his voice, her own name as the person
addressed.

copied(request, answer): the longest run of the same words in his message and the answer outside quotes: at least
MIN_RUN words with a second-person word (YOU) means his sentence seen from his side. own_name(answer): the answer
opens by calling her by her own name. One rewrite, never a replacement; a turn with a tool is not checked (it may
quote). Measured 2026-10-31 over the 200 final answers of that chat since 10-17: 2 hits (10395, 10431), 2 true.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

MIN_RUN = 6
WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)?")
QUOTED = re.compile(r"\"[^\"\n]*\"|“[^”\n]*”|«[^»\n]*»|^\s*>.*$", re.MULTILINE)
YOU = frozenset("tu tuo tua tuoi tue te sei you your yours".split())
OWN_NAME = re.compile(r"^\W*(?:bene|ciao|ok|grazie|allora|salve|buongiorno|buonasera)?[\s,]*carlegid\s*[,!.:;]?\s",
                      re.IGNORECASE)
COPY_NOTE = ("[System note] Your answer repeats the person's own sentence (\"{run}\") with their pronouns unchanged, as "
             "if they were saying it. Write the answer again in your own words, from your side of the talk.")
NAME_NOTE = ("[System note] Your answer calls you by your own name, as if the person's words were yours. Write the "
             "answer again, speaking to the person from your side of the talk.")


def _words(text: str) -> list[str]:
    return [word.lower().replace("’", "'") for word in WORD.findall(text)]


def copied(request: str, answer: str) -> str:
    """The longest copied run of his words that speaks to "you" ("" when none is long enough)."""
    his, hers = _words(str(request or "")), _words(QUOTED.sub(" ", str(answer or "")))
    places = defaultdict(list)
    for index, word in enumerate(his):
        places[word].append(index)
    longest, end, previous = 0, 0, {}
    for index, word in enumerate(hers):
        current = {}
        for place in places.get(word, ()):
            current[place] = previous.get(place - 1, 0) + 1
            if current[place] > longest:
                longest, end = current[place], index + 1
        previous = current
    run = hers[end - longest:end]
    return " ".join(run) if longest >= MIN_RUN and YOU.intersection(run) else ""


def own_name(answer: str) -> bool:
    return OWN_NAME.search(str(answer or "")) is not None


def note(loop: Any, text: str) -> str:
    from engine.agents.loop.delivery_check import applies
    from engine.agents.loop.harness_announced import request_of

    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    if not getattr(agent, "answer_owner_echo_check", False) or not applies(loop) or getattr(loop, "tool_log", None):
        return ""
    run = copied(request_of(loop), text)
    if run:
        return COPY_NOTE.format(run=run[:160])
    return NAME_NOTE if own_name(text) else ""


__all__ = ["COPY_NOTE", "MIN_RUN", "NAME_NOTE", "copied", "note", "own_name"]
