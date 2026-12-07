"""
Deeds CarlEgid cannot do told as its own (agent.answer_deeds_check).

Live 2026-11-03 (chat 00000000, lfm2.5:8b): he told the day's plans, "viene <una parente> e ci accompagna alla
stazione ... poi treno per ...", and the answer was "Sì, la accompagnerò a ... con tua sorella": his relative's deed
told as CarlEgid's. It runs on his computer: it travels when he takes the computer with him (the owner, 2026-10-30:
"tu verrai con me a Parigi", so "partirò con te" and "siamo arrivati" can be true), but it never accompanies,
drives, carries or fetches anyone.

found(text): those deeds in the first person (accompanying or carrying needs a place, "a Pisa", "alla stazione", or
his people, "con tua sorella": "ti accompagno passo passo" is a figure) outside quotes and code, unless the sentence is
a wish, a figure or a denial. At most one rewrite naming them (answer_gates.py); a turn with a tool is not checked.
Measured 2026-11-04 over the 851 answers of the chats: 2 hits ("la accompagnerò a Pisa", "noi che la accompagneremo
alla stazione"), both true; the broader first
version (going, leaving, arriving) hit 8, but those WITH him were true when he took the computer along.
"""

from __future__ import annotations

import re
from typing import Any

from engine.agents.loop.non_words import SHOWN
from engine.assistant.style.abbreviations import safe

# first-person forms (io / noi) of going, coming, travelling, driving, taking someone, coming back home
# Deeds it cannot do even when its computer travels with him (the owner, 2026-10-30: "tu verrai con me a Parigi":
# going, leaving, arriving WITH him can be said): taking or driving someone, fetching someone, carrying them somewhere
PLACE = r"(?:\s+[\w'’]+){0,5}?\s+(?:a|al|alla|allo|fino\s+a|verso|in|da)\s+(?:[A-Z][\w'’]+|stazione|aeroporto|casa|treno)"
SPORT = r"correre|nuotare|ballare|camminare|pedalare|fare\s+(?:jogging|sport|una\s+corsa|una\s+passeggiata)|in\s+palestra"
WITH_HIS = r"(?:\s+[\w'’]+){0,5}?\s+con\s+(?:la\s+|il\s+)?(?:tua|tuo|vostra|vostro)\b"
DEEDS = re.compile(
    rf"\b(?:(?:l[aoie]|ti|vi|ci)\s+)?accompagn(?:o|erò|eremo|iamo|avo)\b(?:{PLACE}|{WITH_HIS})|"
    rf"\b(?:ti|vi|l[aoie])\s+(?:porto|porterò|portiamo){PLACE}|"
    r"\b(?:ti|vi|l[aoie])\s+(?:vengo|verrò|veniamo)\s+a\s+prendere|"
    r"\b(?:guido|guiderò|guidiamo|guideremo)\s+(?:la\s+macchina|l'auto|l'automobile|fino\s+a)|"
    r"\bI(?:'ll| will| am going to|'m going to)\s+(?:drive you|take you to|pick you up|accompany you to)|\bI\s+drove|"
    # a body's deeds WITH him (live 2026-11-06 15:21: "quando vengo con te a correre"): it has no legs to run with
    rf"\b(?:vengo|verrò|veniamo|verremo)\s+(?:anch'io\s+)?con\s+te\s+a\s+(?:{SPORT})|"
    rf"\b(?:corro|correrò|corriamo|correremo|nuoto|nuoterò|nuotiamo|balliamo|balleremo)\s+(?:con\s+te|insieme)\b|"
    r"\bI(?:'ll| will|'m going to| am going to)\s+(?:run|jog|swim|dance|go running|come running)\s+with\s+you|"
    r"\bwe(?:'ll| will)\s+(?:run|jog|swim|dance)\s+together",
    re.IGNORECASE)
FIGURE = re.compile(r"\b(?:se\s+potessi|potessi|vorrei|mi\s+piacerebbe|con\s+il\s+pensiero|col\s+pensiero|"
                    r"idealmente|nel\s+cuore|in\s+spirito|if\s+I\s+could|I\s+wish|in\s+spirit)\b", re.IGNORECASE)
# "non vado a correre" (10356, telling what it does not do): a deed denied is no claim
NEGATED = re.compile(r"\b(?:non|né|mai|never|not|don't|won't)\s+(?:\w+\s+){0,2}$", re.IGNORECASE)
SENTENCE = safe(re.compile(r"(?<=[.!?…])\s+|\n+"))
MAX_NAMED = 3
NOTE = ("[System note] Your answer says that you take, drive or fetch someone, or run, swim or dance with them "
        "({deeds}), but you live on the person's computer and have no body to do it: you travel only when they take "
        "it with them, and you never drive, accompany, fetch anyone or run beside them. What the person told you is "
        "what THEY, or the people they named, do: tell it back with the right person (\"ti accompagna tua sorella\", "
        "\"vai a correre: ti aspetto qui\"), never as yours. Write the answer again.")


def found(text: str) -> list[str]:
    """The first-person deeds of the answer, in order ([] when there is none)."""
    plain = SHOWN.sub(" ", str(text or ""))
    deeds: dict[str, None] = {}
    for sentence in SENTENCE.split(plain):
        if FIGURE.search(sentence):
            continue
        for match in DEEDS.finditer(sentence):
            if not NEGATED.search(sentence[:match.start()]):
                deeds[" ".join(match.group(0).split())] = None
    return list(deeds)


def note(loop: Any, text: str) -> str:
    from engine.agents.loop.delivery_check import applies

    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    if not getattr(agent, "answer_deeds_check", False) or not applies(loop) or getattr(loop, "tool_log", None):
        return ""
    deeds = found(text)
    return NOTE.format(deeds=", ".join(f'"{deed}"' for deed in deeds[:MAX_NAMED])) if deeds else ""


__all__ = ["NOTE", "found", "note"]
