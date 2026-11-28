"""
A direct question answered by asking it back (agent.answer_deflection_check).

Live 2026-11-05 (lfm2.5:8b), three answers in a row: a request to explain herself, a question about her own name
and a question about her friend each got the same ask-back ("which part of your life would you like me to explore?",
"tell me what you would like to share"): each answer copied the last one's ask-back and answered nothing.

THE RULE: the person asks (a question mark at the end, or "dimmi / raccontami / parlami / spiegami") and at least
SHARE of the answer's sentences ask them back what they want (ASK_BACK, Italian and English). Measured on her 896
saved answers: 5 with an ask-back, the 3 live ones at 0.40-0.67 of their sentences, the 2 others (task answers of
October offering more) at 0.08-0.20. One rewrite.
"""

from __future__ import annotations

import re
from typing import Any
from engine.assistant.style.abbreviations import safe

SHARE = 0.34
ASK_BACK = re.compile(
    r"\b(?:dimmi\s+(?:su\s+)?(?:cosa|quale|quali|di\s+cosa|che\s+cosa)|potresti\s+(?:indicarmi|dirmi|specificare)|"
    r"pu[oò][\s‑-]*mi\s+dire|puoi\s+indicarmi|quale\s+(?:aspetto|parte|argomento)|quali\s+aspetti|"
    r"vorresti\s+(?:approfondire|condividere|sapere|che\s+ti)|"
    r"cosa\s+(?:vorresti|desideri|ti\s+interessa)\s+(?:sapere|condividere|approfondire)|fammi\s+sapere\s+(?:cosa|quale|se)|"
    r"in\s+tal\s+caso,?\s+forniscimi|what\s+would\s+you\s+like\s+to\s+(?:know|discuss|share)|which\s+aspect)",
    re.IGNORECASE)
ASKED = re.compile(r"\?\s*$|\b(?:dimmi|raccontami|parlami|spiegami|tell\s+me)\b", re.IGNORECASE)
SENTENCE = safe(re.compile(r"[^.!?\n]+[.!?]?"))
NOTE = ("[System note] The person asked you something directly, and your answer only asks them back what they want "
        "to know. Answer their question yourself, now, from what you know and feel (your note, your memories): give "
        "your own answer in a few sentences, and ask nothing back.")


def deflects(answer: str, request: str) -> bool:
    from engine.assistant.corrections.languages import any_hit       # the other languages switched on (R28.5)

    if not ASKED.search((request or "").strip()) and not any_hit("asked", request or ""):
        return False
    sentences = [piece for piece in SENTENCE.findall(answer or "") if len(piece.strip()) > 3]
    return bool(sentences) and sum(1 for piece in sentences if ASK_BACK.search(piece) or any_hit("ask_back", piece)) \
        >= SHARE * len(sentences)


def note(loop: Any, text: str) -> str:
    from engine.agents.loop.delivery_check import applies
    from engine.agents.loop.harness_announced import request_of

    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    if not getattr(agent, "answer_deflection_check", False) or not applies(loop):
        return ""
    return NOTE if deflects(text, request_of(loop)) else ""


__all__ = ["NOTE", "SHARE", "deflects", "note"]
