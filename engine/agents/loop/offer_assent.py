"""
A bare "si" after an offer of CarlEgid's: the offered action is done (agent.answer_offer_check).

Live 2026-10-18: the answer offered to look the forecast up and asked if he wanted it; the person said yes, he had
asked already; it offered again; he said yes again, look it up; it spoke of itself. Three answers, no weather.

open_turn(loop), before the first model call: when the previous answer ends with an offer (OFFER, in its last LAST
sentences) and the person's message is an assent (ASSENT: "si", "ok", "vai", "certo" with at most REST_WORDS more
words), one note names the offered action. schedule(loop), at a final answer with no tool run: when the offer's
sentences name a tool CarlEgid can call by itself (harness_announced.tool_for: weather, hardware_sensors, locate_me),
the call is made; else the note stood alone. Measured 2026-10-31 over the 200 final answers of that chat since 10-17:
8 assent-like messages, 3 hits (9408, 9410, 9723), 3 true; refused by hand-picked cases: "va bene grazie", "certo che
puoi a me si".
"""

from __future__ import annotations

import logging
import re
from typing import Any
from engine.assistant.style.abbreviations import safe

logger = logging.getLogger(__name__)

LAST = 3                                # sentences of the previous answer that are read
REST_WORDS = 6
SENTENCE = safe(re.compile(r"[^.!?\n]+[.!?]*"))  # Multilingual model-input data: a first-person offer, never "non posso"
OFFER = re.compile(r"(?<!non )(?<!\w)(?:posso|potrei|vuoi che|vorresti che|preferisci che|desideri che|vuoi provare|"
                   r"would you like me|shall i|should i|want me to|do you want me)(?!\w)", re.IGNORECASE)
ASSENT = re.compile(r"^\W*(?:s[iìí]|ok(?:ay)?|vai|certo|fallo|procedi|yes|sure|go ahead)(?!\w)(?!\s+che\b)(?P<rest>.*)$",
                    re.IGNORECASE | re.DOTALL)
CLOSING = re.compile(r"(?<!\w)(?:grazie|thanks|thank you|basta|lascia stare|non serve)(?!\w)", re.IGNORECASE)
NOTE = ("[System note] The person said yes to what you offered at the end of your last answer: \"{offer}\". Do it now "
        "with your tools, in this turn: no new question, no apology.")
RAN_NOTE = ("[System note] The person said yes to your offer (\"{offer}\"), so CarlEgid ran {tool} itself (the call "
            "above). Answer from its result only. If it failed, say so and give its error.")


def offered(previous: str) -> str:
    """The last sentences from the offer on ("" when the answer does not end with an offer)."""
    sentences = [item.strip() for item in SENTENCE.findall(str(previous or "")) if item.strip()][-LAST:]
    for index, sentence in enumerate(sentences):
        if OFFER.search(sentence):
            return " ".join(sentences[index:])
    return ""


def assents(request: str) -> bool:
    found = ASSENT.match(str(request or "").strip())
    return found is not None and len(found["rest"].split()) <= REST_WORDS and not CLOSING.search(found["rest"])


def _enabled(loop: Any) -> bool:
    from engine.agents.loop.delivery_check import applies

    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    return bool(getattr(agent, "answer_offer_check", False)) and applies(loop)


def open_turn(loop: Any) -> None:
    """The note of the turn's first step (from turn_notices). Never raises: an extra."""
    from engine.agents.loop.harness_announced import request_of

    if getattr(loop, "_offer_text", None) is not None or not _enabled(loop):
        return
    previous = str(getattr(loop, "_previous_answer", "") or "")
    offer = offered(previous) if assents(request_of(loop)) else ""
    loop._offer_text = " ".join(SENTENCE.findall(previous)[-LAST:]) if offer else ""
    if offer:
        logger.info("The person assented to an offer of her last answer: one note")
        loop._trace.event("offer_assent", "assent to an offer: note added", problem=True)
        loop.add_note(NOTE.format(offer=offer.replace('"', "'")[:200]))


def schedule(loop: Any) -> str:
    """The offered tool for the next step, at a final answer with no tool run ("" = nothing scheduled)."""
    from engine.agents.loop.harness_announced import tool_for
    from engine.core.ids import new_id

    text = getattr(loop, "_offer_text", "") or ""
    if not text or getattr(loop, "tool_log", None) or getattr(loop, "harness_call", None) is not None:
        return ""
    found = tool_for(loop, text)
    if found is None:
        return ""
    name, arguments = found
    loop.harness_call = {"id": new_id(), "name": name, "arguments": arguments}
    loop.harness_note = RAN_NOTE.format(offer=text.replace('"', "'")[:200], tool=name)
    loop._offer_text = ""
    logger.info("Assent to an offer and no call: CarlEgid calls %s", name)
    loop._trace.event("harness_announced", f"CarlEgid runs {name} (offered, assented)", problem=True)
    return name


__all__ = ["NOTE", "RAN_NOTE", "assents", "offered", "open_turn", "schedule"]
