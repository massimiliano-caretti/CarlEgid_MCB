"""
Reflection BEFORE answering (a short structured check) and AFTER (what the user taught), by rules.

pre_answer(analysis, known) -> Check: what is KNOWN (facts given by CarlEgid's own data: the calendar, the diary,
the "here and now" note), what is ASSUMED (each cue of pragmatics.py read as an inference, with its confidence), what
to ASK (the questions of an unsure analysis) and the certainty word to use: "sure" only when nothing is assumed below
SURE_CONFIDENCE and nothing must be asked, "think" when something is inferred, "ask" when a question comes first.
Lighter than long thinking: no model call. The claim checker and adaptive thinking stay as they are; this only gives
the model the words for what it knows and what it guesses.

after_turn(user_text) -> the preferences and corrections the user STATED ("preferisco...", "non mi piace...", "call
me...", "no, I meant..."): kept in the diary entry as "learned" and turned into proposals the user confirms
(consolidate in proactive.py). Explicit "remember that..." / "from now on..." are already saved by the correction
learner (engine/memory/correction_learner/) and are skipped here.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from engine.domains.everyday.presence.pragmatics import Analysis

SURE_CONFIDENCE = 0.8

PREFERENCE_RULES: tuple[tuple[re.Pattern, str, str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), kind, template) for pattern, kind, template in (
        (r"\b(?:io\s+)?preferisco\s+([^.!?\n]{3,80})", "preference", "The user prefers {0}"),
        (r"\bnon\s+mi\s+piace\s+([^.!?\n]{3,80})", "dislike", "The user does not like {0}"),
        (r"\bmi\s+piace\s+(?:molto\s+)?([^.!?\n]{3,80})", "preference", "The user likes {0}"),
        (r"\bodio\s+([^.!?\n]{3,80})", "dislike", "The user hates {0}"),
        (r"\bchiamami\s+(?!(?:back|later|tomorrow|tonight|again|now|soon|domani|dopo|stasera|più\s+tardi|presto|subito|ancora)\b)([A-ZÀ-Ýa-zà-ÿ]{2,30})", "name", "The user wants to be called {0}"),
        (r"\bi\s+(?:really\s+)?prefer\s+([^.!?\n]{3,80})", "preference", "The user prefers {0}"),
        (r"\bi\s+(?:don'?t|do\s+not)\s+like\s+([^.!?\n]{3,80})", "dislike", "The user does not like {0}"),
        (r"\bi\s+(?:really\s+)?(?:like|love)\s+([^.!?\n]{3,80})", "preference", "The user likes {0}"),
        (r"\bi\s+hate\s+([^.!?\n]{3,80})", "dislike", "The user hates {0}"),
        (r"\bcall\s+me\s+(?!(?:back|later|tomorrow|tonight|again|now|soon|domani|dopo|stasera|più\s+tardi|presto|subito|ancora)\b)([A-Za-z]{2,30})\b", "name", "The user wants to be called {0}"),
        (r"\bnon\s+sono\s+([^,.!?\n]{2,40}),\s*sono\s+([^.!?\n]{2,40})", "correction",
         "The user is {1}, not {0}"),
        (r"\bi'?m\s+not\s+([^,.!?\n]{2,40}),\s*i'?m\s+([^.!?\n]{2,40})", "correction", "The user is {1}, not {0}"),
    ))
# Already saved by the correction learner, or not about the user
EXPLICIT = re.compile(r"\b(ricorda(?:ti)?\s+che|d'ora\s+in\s+poi|da\s+adesso|remember\s+that|from\s+now\s+on|"
                      r"always|never|sempre|mai)\b", re.IGNORECASE)
NOT_ABOUT_USER = re.compile(r"\b(code|codice|function|funzione|file|script|bug|test)\b", re.IGNORECASE)


@dataclass
class Check:
    know: list[str] = field(default_factory=list)
    assume: list[str] = field(default_factory=list)
    ask: list[str] = field(default_factory=list)
    certainty: str = "sure"                    # sure | think | ask

    @property
    def wording(self) -> str:
        return {"sure": 'You may say "I\'m sure" only about the facts listed as known.',
                "think": 'Say "I think" / "probably" for what is assumed; say "I\'m sure" only for known facts.',
                "ask": "Ask the question first; do not guess."}[self.certainty]

    def to_dict(self) -> dict:
        return {**asdict(self), "wording": self.wording}


def pre_answer(analysis: Analysis, known: list[str] | None = None) -> Check:
    check = Check(know=[k for k in (known or []) if k])
    for cue in analysis.cues:
        check.assume.append(f"{cue.kind} ({cue.confidence:.2f}): {cue.hint}")
    check.ask = list(analysis.questions)
    if analysis.ask:
        check.certainty = "ask"
    elif any(cue.confidence < SURE_CONFIDENCE for cue in analysis.cues) or analysis.corrected_text:
        check.certainty = "think"
    return check


def _clean(value: str) -> str:
    value = " ".join(str(value or "").split()).strip(" ,;:")
    return re.split(r"\s+(?:ma|but|e\s+poi|and\s+then|perché|because)\s+", value, maxsplit=1)[0][:80]


def after_turn(user_text: str) -> list[dict]:
    """The preferences / corrections the user stated in this message ([] when none, or when explicit)."""
    text = str(user_text or "")
    if not text.strip() or EXPLICIT.search(text) or NOT_ABOUT_USER.search(text) or len(text) > 600:
        return []
    found: list[dict] = []
    for pattern, kind, template in PREFERENCE_RULES:
        match = pattern.search(text)
        if not match:
            continue
        values = [_clean(group) for group in match.groups()]
        if not all(values):
            continue
        fact = template.format(*values)
        if not any(item["text"] == fact or item["span"] in match.group(0) for item in found):
            found.append({"kind": kind, "text": fact, "span": match.group(0).strip()[:120], "inferred": True})
    # "mi piace" inside "non mi piace": keep only the negative one
    spans = [item["span"].lower() for item in found]
    return [item for item in found
            if not (item["kind"] == "preference" and any(item["span"].lower() in other and other != item["span"].lower()
                                                         for other in spans))][:3]
