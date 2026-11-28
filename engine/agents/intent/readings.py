"""
Two readings of a request (agent.readings, off until its A/B; the owner, 26 November 2026): a phrase that can be
taken two MATERIALLY different ways (they would change what is built or answered) is acted on in its likelier
reading, and the answer ends with one line saying which reading was taken, why, and that the other one is a word
away ("Ho inteso X perché ...; se intendevi Y, dimmelo e lo cambio"). A wrong pick that would be costly or cannot be
undone (deleting, sending outside, much wasted work) asks ONE question instead, through clarify.py's own path (at
most one per task, never when nobody can answer). A clear request gets neither: a useless clarification is a
regression (clarify.py's rule). Research and design: docs/research/2026-11-26-ambiguous-readings.md.

Where the reading comes from, with no model call of its own:
  - a turn with the requirements side question (modes/requirements.py: long or structured coding requests): the
    same answer may carry one READING line (REQUEST_LINE); parse() reads it, decide() picks ask or state, the Intent
    section says it (contract.py), and the final answer that drops the line is withdrawn once (loop/reading_line.py);
  - any other turn: the main step itself decides, from one standing line of the turn note (readings_note.py).

stated(text, reading): the answer says the reading it took (multilingual phrasing, or the other reading named in
its last sentences): the final check and the A/B grade read the same function.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

ASK, STATE = "ask", "state"
FIELD_CHARS = 160
SEPARATOR = re.compile(r"\s*\|\|\s*|\s+\|\s+")
COSTLY = re.compile(r"^(?:costly|yes|true|expensive|irreversible|caro|costoso|s[iì])\b", re.IGNORECASE)
EMPTY = re.compile(r"^(?:none|n/?a|nothing|no|nessun[oa]?|-+|\.+)\.?$", re.IGNORECASE)

# Model-facing (English): the side question's optional line, and the Intent section's lines
REQUEST_LINE = ("READING: <only when a phrase of the request has two readings that would change the result> "
                "phrase || the reading you will act on || why it is the likelier || the other reading || "
                "costly or cheap (costly = a wrong pick deletes, sends outside or wastes much work) (at most 1)\n")
STATE_LINE = "Two readings of \"{phrase}\": act on \"{chosen}\" ({why}); the other one: \"{other}\""
STATE_END_LINE = ("End the answer with ONE line in the user's language: which reading you took and why, and that you "
                  "will change it if they meant the other")
ASK_UNKNOWN = "which reading of \"{phrase}\" is meant"
ASK_LINE = "The question offers both readings: \"{chosen}\" (your default, first) or \"{other}\""

# The answer says which reading it took (the statement and its offer, in the languages of the detectors)
_TOOK = (r"ho\s+(?:inteso|interpretato|capito|pensato|considerato|preso)|l['’]ho\s+(?:intes[oa]|interpretat[oa]|"
         r"pres[oa])|ho\s+dato\s+per\s+scontato|ho\s+supposto|ho\s+immaginato|i\s+(?:took|read|understood|assumed|"
         r"interpreted|went\s+with)|i['’]ve\s+(?:taken|read|assumed|interpreted)|j['’]ai\s+(?:compris|interprété|"
         r"supposé|pris)|he\s+(?:entendido|interpretado|supuesto|tomado)|lo\s+he\s+entendido|ich\s+habe\s+[^.]{0,40}"
         r"(?:verstanden|interpretiert|angenommen)|entendi|interpretei|supus")
_OFFER = (r"se\s+(?:invece\s+)?intendevi|se\s+volevi|se\s+invece|se\s+preferisci|if\s+you\s+meant|if\s+you\s+(?:had\s+)?"
          r"(?:wanted|mean)|si\s+tu\s+voulais|si\s+vous\s+vouliez|si\s+(?:te\s+)?refer[ií]as|si\s+quer[ií]as|"
          r"falls\s+du\s+[^.]{0,30}meintest|wenn\s+du\s+[^.]{0,30}meintest|se\s+voc[eê]\s+quis|"
          r"dimmelo|fammelo\s+sapere|tell\s+me|let\s+me\s+know|dis-le-moi|dime|sag\s+(?:es\s+)?mir|me\s+diga")
TOOK = re.compile(rf"(?<!\w)(?:{_TOOK})(?!\w)", re.IGNORECASE)
OFFER = re.compile(rf"(?<!\w)(?:{_OFFER})(?!\w)", re.IGNORECASE)
_WORD = re.compile(r"[\w'-]{4,}", re.UNICODE)
SENTENCE = re.compile(r"[^.!?\n]+[.!?]*")
TAIL_SENTENCES = 3
LINE_FIELD = 70
MAX_ASKED = 3                                # contract.MAX_UNKNOWNS (contract.py imports this module)
OTHER_SHARE = 0.6


@dataclass
class Reading:
    phrase: str
    chosen: str
    why: str
    other: str
    costly: bool = False
    decision: str = ""                       # ask | state | "" (not decided yet)

    def to_state(self) -> dict:
        return asdict(self)

    @classmethod
    def from_state(cls, state) -> "Reading | None":
        if not isinstance(state, dict) or not state.get("phrase") or not state.get("other"):
            return None
        decision = state.get("decision") if state.get("decision") in (ASK, STATE) else ""
        return cls(*(" ".join(str(state.get(key) or "").split())[:FIELD_CHARS]
                     for key in ("phrase", "chosen", "why", "other")), bool(state.get("costly")), decision)


def _clean(text: str) -> str:
    return " ".join(str(text or "").strip().strip("*\"'«»“”").split())[:FIELD_CHARS]


def parse(value: str) -> Reading | None:
    """The READING line's value ("phrase || chosen || why || other || costly"), None when malformed or empty."""
    value = str(value or "").strip()
    if not value or EMPTY.match(value):
        return None
    parts = [_clean(part) for part in SEPARATOR.split(value)]
    if len(parts) < 4 or not all(parts[:4]):
        return None
    phrase, chosen, why, other = parts[:4]
    if chosen.lower() == other.lower():
        return None                          # one reading only: nothing to tell apart
    return Reading(phrase, chosen, why, other, bool(COSTLY.match(parts[4])) if len(parts) > 4 else False)


def decide(reading: Reading | None, contract, ask_setting: str = "auto") -> str:
    """
    ASK when a wrong pick is costly and a question is allowed (clarify.py's conditions: the setting, somebody to
    answer, the task's first question, not a follow-up), or when the turn asks its question anyway: the reading joins
    the contract's unknowns and its clarification becomes ASK (one question for all of them). Else STATE. Sets
    reading.decision; "" without one.
    """
    if reading is None:
        return ""
    blocked = (str(ask_setting or "auto").lower() == "never" or contract.autonomous or contract.clarify_asked
               or bool(contract.follows_up))
    if (reading.costly or contract.clarify == ASK) and not blocked:   # a question already asked: it joins it
        reading.decision = ASK
        question = ASK_UNKNOWN.format(phrase=reading.phrase[:40])
        contract.unknowns = ([question] + [u for u in contract.unknowns if u != question])[:MAX_ASKED]
        contract.clarify = ASK
    else:
        reading.decision = STATE
    return reading.decision


def lines(reading: Reading | None) -> list[str]:
    """The Intent section's lines of a decided reading ([] without one); each field cut to LINE_FIELD characters."""
    if reading is None or not reading.decision:
        return []
    cut = {key: _cut(getattr(reading, key)) for key in ("phrase", "chosen", "why", "other")}
    if reading.decision == ASK:
        return [ASK_LINE.format(**cut)]
    return [STATE_LINE.format(**cut), STATE_END_LINE]


def _cut(text: str) -> str:
    return text if len(text) <= LINE_FIELD else text[:LINE_FIELD - 3].rstrip() + "..."


def _words(text: str) -> set[str]:
    return {word.lower()[:5] for word in _WORD.findall(text or "")}


def stated(text: str, reading: Reading | None = None) -> bool:
    """The answer says which reading it took: "I took ... / if you meant ..." in its last sentences, or (any
    language) the other reading named there."""
    sentences = [s.strip() for s in SENTENCE.findall(text or "") if s.strip()]
    tail = " ".join(sentences[-TAIL_SENTENCES:])
    if TOOK.search(tail) and OFFER.search(tail):
        return True
    words = _words(reading.other) if reading is not None else set()
    return bool(words) and len(words & _words(tail)) / len(words) >= OTHER_SHARE


def asks_readings(text: str) -> bool:
    """A question offering two readings ("intendi X o Y?", "do you mean X or Y?"): the A/B's false clarification."""
    for sentence in SENTENCE.findall(text or ""):
        if sentence.strip().endswith("?") and re.search(
                r"(?<!\w)(?:intendi|intendevi|vuoi\s+dire|ti\s+riferisci|preferisci|do\s+you\s+mean|did\s+you\s+mean|"
                r"you\s+mean|would\s+you\s+(?:like|prefer)|should\s+i|devo|meinst\s+du|tu\s+veux\s+dire|"
                r"quieres\s+decir)(?!\w)", sentence, re.IGNORECASE) and re.search(r"(?<!\w)(?:o|or|oppure|ou|oder)(?!\w)",
                                                                                     sentence, re.IGNORECASE):
            return True
    return False


__all__ = ["ASK", "STATE", "REQUEST_LINE", "Reading", "asks_readings", "decide", "lines", "parse", "stated"]
