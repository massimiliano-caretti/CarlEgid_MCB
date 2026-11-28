"""A correction in the user's words, and the rule it may state."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    pass

from engine.memory.correction_learner.common import (
    CORRECTION_LEAD,
    CORRECTION_MARKERS,
    DURABLE_WEAK_MARKERS,
    LEAD_IN,
    MAX_RULE_CHARS,
    GREETING_MARKERS,
    MIN_PROPOSAL_WORDS,
    RULE_MARKERS,
    STATED_RULE,
    STRONG_MARKERS,
    UNDO_MARKERS,
)


@dataclass
class CorrectionSignal:
    kind: str                 # "explicit" | "implicit"
    reason: str               # what was detected (for the model and the logs)
    sentence: str             # the sentence of the user's message that carries it
    strong: bool = False      # strong explicit marker: provisional rule saved at once
    reverted: list[str] = field(default_factory=list)   # labels of the restore points the user rolled back


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?。！？])\s+|\n+", text.strip())
    return [p.strip() for p in parts if p.strip()]


def clean_user_text(text: str) -> str:
    """The user's own words: notes added by the engine ("[Message sent from Telegram...]") removed."""
    text = text or ""
    while text.startswith("[") and "]\n\n" in text[:600]:
        text = text.split("]\n\n", 1)[1]
    return text.strip()


def is_greeting(sentence: str) -> bool:
    return any(p.search(sentence) for p in GREETING_MARKERS)


def detect_correction(text: str) -> CorrectionSignal | None:
    """Explicit correction or lasting preference in the user's message (None = nothing)."""
    text = clean_user_text(text)
    if not text or len(text) > 4000:
        return None
    sentences = [sentence for sentence in _sentences(text) if not is_greeting(sentence)]
    for sentence in sentences:
        if any(p.search(sentence) for p in STRONG_MARKERS):
            question = sentence.rstrip().endswith(("?", "？"))
            return CorrectionSignal("explicit", "explicit correction or lasting preference", sentence[:400],
                                    strong=not question)
    for sentence in sentences:
        if any(p.search(sentence) for p in DURABLE_WEAK_MARKERS):
            return CorrectionSignal("explicit", "possible lasting preference (needs judgement)", sentence[:400])
    for sentence in sentences:
        if any(p.search(sentence) for p in CORRECTION_MARKERS):
            return CorrectionSignal("implicit", "the user corrected the assistant without asking for a lasting rule",
                                    sentence[:400])
    for sentence in sentences:
        if any(p.search(sentence) for p in RULE_MARKERS) and not sentence.rstrip().endswith(("?", "？")):
            return CorrectionSignal("implicit", STATED_RULE, sentence[:400])
    for sentence in sentences:
        if any(p.search(sentence) for p in UNDO_MARKERS):
            return CorrectionSignal("implicit", "the user asked to undo or revert what the assistant did", sentence[:400])
    return None


def proposal_text(user_text: str) -> str:
    """
    The rule an implicit correction suggests, in the user's own words ("" when the words carry no rule, e.g. a bare
    "undo that": the model writes it from the context then). Sentences that are only a correction or an undo are dropped.
    """
    kept = []
    for sentence in _sentences(clean_user_text(user_text)):
        rest = CORRECTION_LEAD.sub("", sentence, count=1).strip()
        if any(p.search(rest) for p in UNDO_MARKERS) and len(rest.split()) <= 6:
            continue
        if len(re.findall(r"\w+", rest)) >= MIN_PROPOSAL_WORDS or (rest and not re.search(r"[a-zA-Z]", rest)):
            kept.append(rest)
    if not kept:
        return ""
    text = " ".join(kept)[:MAX_RULE_CHARS * 2]
    return heuristic_rule(text) if len(re.findall(r"\w+", text)) >= MIN_PROPOSAL_WORDS or not re.search(r"[a-zA-Z]", text) else ""


def heuristic_rule(sentence: str) -> str:
    """Provisional wording of the rule: the user's sentence without the lead-in ("from now on, ...")."""
    rule = LEAD_IN.sub("", sentence.strip()).strip(" ,;:")
    rule = rule[:1].upper() + rule[1:] if rule else sentence.strip()
    if rule and rule[-1] not in ".!。！":
        rule += "."
    return rule[:MAX_RULE_CHARS]
