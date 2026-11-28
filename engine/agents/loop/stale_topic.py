"""
An answer to the person's previous message, not to this one (agent.answer_stale_topic_check).

Live 2026-11-05 (lfm2.5:8b): a request for a 3D-printable STL model got the answer to a question about her friend
asked seven minutes before; the request itself went unanswered.

THE RULE: the answer names someone or something (a capitalised name) of the person's PREVIOUS message that this one
does not name, and shares no content word with this message (STOP words left out, a shared 5-letter stem counts); a
message that follows up on the previous one (FOLLOW_UP: "avete", "lei", "loro", "insieme"...) never counts. Measured
on her 897 saved answers: 3 hits - the live one, "Stavo organizzando la partenza con tua sorella Paola" to "cosa
stavi facendo?" (03/11, Paola of the message before) and "Buonanotte" to "correggi l'errore" (06/10). One rewrite.

Live 2026-11-06 15:27 (chat 00000000, qwen3.5:9b): "che cosa hai sentito oggi ?" got an answer saying she had not
talked with her friend yet - the answer to the question before it ("how is it going with <friend>, did you talk
today?"), missed three ways: the message holds one content word only (two were required), the friend's name was
written in lower case (capitals only), and the
message before was "cosa vi siete dette", sent while she worked (only the last one was read). Now: one content word
is enough; the previous EXCHANGE is read (harness_show.previous_exchange: every message between the two answers
before); a person of the framework (persons.known_names) counts in any case; stems lose their last vowel ("sola" /
"solo"); a follow-up ("continua", "perché?") never counts, nor a name said to someone ("Ciao Marco!": VOCATIVE).
Measured on her 708 saved answers: 3 hits - a goodnight (06/10), the live one, and an offer to keep talking with him or
her friend after a compliment (borderline); the one of 03/11 no longer counts ("stavi" / "Stavo" share a stem).
"""

from __future__ import annotations

import re
from typing import Any

STOP = frozenset("""il lo la i gli le un una uno di a da in con su per tra fra e o ma se che chi non mi ti si ci vi ne è
sono sei hai ho ha come cosa quando dove perché perche anche più piu molto poco tutto tutti questo quello qui qua oggi
ieri domani mio tuo suo mia tua sua miei tuoi tue sai puoi fai vuoi dimmi ciao bene grazie si no ok allora poi già
ancora sempre mai the and you your can what how""".split())
NAME = re.compile(r"\b[A-ZÀ-Ý][a-zà-ÿ]{2,}\b")
WORD = re.compile(r"[a-zà-ÿ0-9]{3,}")
FOLLOW_UP = re.compile(r"\b(?:avete|voi|lei|lui|loro|insieme|di\s+lei|con\s+lei|di\s+lui|they|them|she|he|her|him|"
                       r"continua\w*|vai\s+avanti|prosegui\w*|e\s+poi|perch\w*|come\s+mai|continue|go\s+on|why|"
                       r"and\s+then)\b", re.IGNORECASE)
# a name said to someone (a greeting, a call), not a topic: "Ciao <name>!", "..., Alex."
VOCATIVE = (r"(?:\b(?:ciao|salve|buongiorno|buonasera|buonanotte|hi|hello|hey|dear|car[oa])\s+{name}\b|"
            r",\s*{name}\s*[.!?]|^\s*{name}\s*[,!])")
NOTE = ("[System note] Your answer replies to the person's previous message (it speaks of {name}), not to this one. "
        "Their message now is: \"{request}\". Answer THIS message, and use your tools when it asks for something you "
        "can do.")


def _stems(text: str, own: str = "") -> set[str]:
    """5-letter stems without their last vowel: "sola" / "solo", "senti" / "sento" share one."""
    return {re.sub(r"[aeiouàèéìòù]$", "", word[:5]) for word in WORD.findall((text or "").lower())
            if word not in STOP and word != own}


def _names(text: str, own: str = "") -> set[str]:
    return {name for name in NAME.findall(text or "") if name.lower() not in STOP and name != own}


def stale(answer: str, request: str, previous: str, own: str = "", known: tuple[str, ...] = ()) -> str:
    """The name of the previous message the answer speaks of, when it answers that one ("" otherwise)."""
    current = _stems(request, own.lower())
    if not current or FOLLOW_UP.search(request or "") or not previous:
        return ""
    if _stems(answer, own.lower()) & current:
        return ""
    # a name the previous exchange spoke of: capitalised there, or a person of the framework (`known`) in any case
    # (her friend's name in lower case, live 2026-11-06 15:27); not named now; never a name said to someone (VOCATIVE)
    def said(name: str, text: str, anycase: bool) -> bool:
        return bool(re.search(rf"\b{re.escape(name)}\b", text or "", re.IGNORECASE if anycase else 0))

    lowered = {name.lower() for name in known if name}
    old = [name for name in sorted(_names(answer, own)) if not said(name, request, True)
           and said(name, previous, name.lower() in lowered)
           and not re.search(VOCATIVE.format(name=re.escape(name)), answer or "", re.IGNORECASE | re.MULTILINE)]
    return old[0] if old else ""


def note(loop: Any, text: str) -> str:
    from engine.agents.loop.delivery_check import applies
    from engine.agents.loop.harness_announced import request_of
    from engine.agents.loop.harness_show import previous_exchange
    from engine.core import persons

    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    if not getattr(agent, "answer_stale_topic_check", False) or not applies(loop):
        return ""
    request = request_of(loop)
    name = stale(text, request, previous_exchange(loop), persons.name(persons.speaker()), persons.known_names())
    return NOTE.format(name=name, request=request.replace('"', "'")[:300]) if name else ""


__all__ = ["NOTE", "note", "stale"]
