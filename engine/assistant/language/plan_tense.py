"""
A plan of the person told as the present (personality.plan_tense_check, off until its A/B): the owner's chat of
24 November 2026, 06:22-06:24 -- "what do you have planned today at <a university>?" and "how is the work ... in <a
city> going?", while his memories dated that stay months ahead (engine/memory/plan_dates.py).

  plans(memories, today)  {name stem: first day} of the names (capitalised words, four letters or more) of the
                          project memories whose plan has not begun (plan_dates.plan_span; superseded ones left out)
  found(text, plans)      (start, end, first day) of each sentence that names one of them as the present: a now word
                          ("oggi", "adesso", "today", "now") or a question of the work in progress ("come procede",
                          "cosa hai in programma", "stai lavorando", "how is ... going"), and no word of the future
                          (a future verb, "quando", "prossimo", a month, "will", "next")

The kind it gives (plan_as_present, its reason in speech_checks.REASONS) goes through the self-claim check like every
other: one rewrite, then the sentence cut. Pure text, no model; Italian and English; the same for a male person (his words are not read here).
"""

from __future__ import annotations

import re
from datetime import date

from engine.assistant.language.self_claim_words import sentences
from engine.memory.plan_dates import NAME, STEM, STOP, months, plan_span, superseded

KIND = "plan_as_present"
_I = re.IGNORECASE
NOW = re.compile(r"(?<!\w)(?:oggi|adesso|ora|in\s+questo\s+momento|in\s+questi\s+giorni|attualmente|today|now|"
                 r"right\s+now|these\s+days|currently)(?!\w)", _I)
PROGRESS = re.compile(r"(?<!\w)(?:come\s+(?:procede|procedono|va|vanno|ti\s+trovi)|cosa\s+(?:fai|stai\s+facendo|hai\s+in\s+"
                      r"programma)|stai\s+(?:lavorando|studiando|facendo)|how\s+(?:is|are)\s+[\w\s]{1,40}?\s+going|"
                      r"what\s+are\s+you\s+doing|are\s+you\s+(?:working|studying))(?!\w)", _I)
FUTURE = re.compile(r"(?<!\w)(?:quando|prossim[oaie]|tra\s+(?:qualche|un|una|pochi)|will|going\s+to|when|next|soon|"
                    r"presto|[a-zà-ÿ]{3,}(?:rai|remo|rete|ranno|rò|rà))(?!\w)", _I)


def plans(memories: list[dict], today: date) -> dict[str, str]:
    """{name stem: the plan's first day} of the plans not begun yet."""
    found: dict[str, str] = {}
    for memory in memories:
        span = plan_span(memory)
        if span is None or today >= span[0] or superseded(memory):
            continue
        text = f"{memory.get('description') or ''}\n{memory.get('content') or ''}"
        for name in NAME.findall(text):
            if name.lower() not in STOP:
                found.setdefault(name.lower()[:STEM], span[0].isoformat())
    return found


def found(text: str, plan_names: dict[str, str]) -> list[tuple[int, int, str]]:
    """(start, end, first day) of the sentences telling a plan not begun as the present."""
    if not plan_names:
        return []
    out = []
    for start, end in sentences(text or ""):
        sentence = (text or "")[start:end]
        if not (NOW.search(sentence) or PROGRESS.search(sentence)) or FUTURE.search(sentence) \
                or months(sentence, date.today()):
            continue
        named = [plan_names[word.lower()[:STEM]] for word in re.findall(r"\b[A-ZÀ-Ý][^\W\d_]{3,}", sentence)
                 if word.lower()[:STEM] in plan_names]
        if named:
            out.append((start, end, min(named)))
    return out


__all__ = ["KIND", "plans", "found"]
