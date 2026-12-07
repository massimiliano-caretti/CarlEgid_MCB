"""
A table given to a question about CarlEgid (agent.answer_personal_table_check).

Live 2026-11-04 00:25 (chat 00000000, lfm2.5:8b): after a weather table asked for, "ti piace andare al mare? e la
montagna ti piace?" got a table, "Mare sulla spiaggia | Non verificata (non conosco)": the form of the previous answer
carried over to a question about its tastes. A question about CarlEgid (PERSONAL: what it likes, prefers, thinks,
feels) is answered in plain words: an answer with ROWS or more table rows to it, when the person did not ask for a table
(ASKED), gets one rewrite. Measured over the 851 answers of the chats: 1 hit, that one.
"""

from __future__ import annotations

import re
from typing import Any

PERSONAL = re.compile(r"\bti\s+piac\w*|\bpreferisci\b|\bti\s+senti\b|\bcome\s+stai\b|\b(?:cosa|che)\s+(?:ne\s+)?pensi\b|"
                      r"\bsei\s+(?:felice|triste|contenta|stanca|gelosa)|\bti\s+sto\b|\bdo\s+you\s+(?:like|prefer)|"
                      r"\bhow\s+do\s+you\s+feel", re.IGNORECASE)
# a greeting is personal too (live 2026-11-05 06:05: "Buongiorno <its name>" got a table of Rome's weather)
GREETING = re.compile(r"^\W*(?:ciao|buongiorno|buon\s?pomeriggio|buonasera|buonanotte|salve|hey|ehi|hi|hello|"
                      r"good\s+(?:morning|evening|night))\b", re.IGNORECASE)
ASKED = re.compile(r"tabell|table|confront|compar|schema|elenc|lista|\blist\b|colonn|griglia", re.IGNORECASE)
ROW = re.compile(r"^\s*\|.*\|\s*$", re.MULTILINE)
ROWS = 3
NOTE = ("[System note] The person greeted you or asked you about yourself, and your answer is a table. Answer in your "
        "own words, in one to three sentences, as a person greets back or tells what she likes, prefers or feels: your "
        "tastes are yours to say, never \"not verified\". Write the answer again.")


def table_for_her(answer: str, request: str) -> bool:
    return (bool(PERSONAL.search(request or "") or GREETING.match(request or "")) and not ASKED.search(request or "")
            and len(ROW.findall(answer or "")) >= ROWS)


def note(loop: Any, text: str) -> str:
    from engine.agents.loop.delivery_check import applies
    from engine.agents.loop.harness_announced import request_of

    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    if not getattr(agent, "answer_personal_table_check", False) or not applies(loop):
        return ""
    return NOTE if table_for_her(text, request_of(loop)) else ""


__all__ = ["NOTE", "note", "table_for_her"]
