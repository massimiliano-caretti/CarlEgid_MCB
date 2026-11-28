"""
Reading the other person (TODO_PERSONALITY R15.5 a-c; the self's side is engine/assistant/personality/
person_appraisal.py, setting personality.person_appraisal, OFF by default). Presence owns the reading of the user's
words: this module is pure (no I/O beyond the catalogs, no model, nothing of the text kept) and gives three readings
and their fusion. Every result is "a cue to adapt the style, not a diagnosis" (tone.DISCLAIMER).

  (a) outcome_of(text): what the message REPORTS happened to the person -- an outcome that went badly or a loss
      (congruence -1), one that went well (+1), both or none (0) -- and their coping (low / high / "") from cue lists
      in the 8 catalogs (presence/cue_words.py syntax). A question is not a report: a sentence ending in "?" is
      skipped. Within one sentence a bad outcome wins over a good one ("non è andata bene" holds "è andata bene").
      The sentences found are returned to the caller for the relevance to the person's goals (the self reads the
      situation model; the sentences are never stored).
  (b) text_features() / text_deviations(): a per-person TEXT baseline, as tone.voice_cues does for the voice --
      length (log words), exclamation marks, an ellipsis, emoji, the hour, the reply latency (log seconds; only a
      reply within LATENCY_MAX_S, a later message is a return, not a reply). A number is different when it is
      outside the person's mean by more than tone.CHANGE_SDS of their spread; a mark (emoji, "!", "...") is different
      when this message has it and the person almost never does (share <= RARE) or lacks it and they almost always
      do (share >= USUAL); the hour is unusual when at most RARE of their messages fall within HOUR_SPAN hours of
      it. No cue below MIN_SAMPLES messages of theirs.
  (c) fuse(sources): the cues of every source -- the words (tone.py: upset, happy, tired, hurried), the appraisal,
      the baseline's deviations, the voice (the last voice-tone reading of the person, if fresh) -- fused per kind
      into one confidence, plus the main cue and the sources behind it.

SCIENCE
  Appraisal (Lazarus 1991; Scherer 2009): an emotion follows the appraisal of what happens against one's goals --
  its relevance, its congruence (helps or harms the goal) and the coping potential; ESTABLISHED as a framework.
  Constructed emotion (Barrett 2017): there is no fixed signature of an emotion in words, face or voice; a cue means
  something only against the person's own usual and the situation; hence baselines per person, cues with a
  confidence and never a diagnosis. Text and voice as separate channels whose agreement raises the confidence
  (multimodal affect recognition: D'Mello & Kory 2015, a modest gain of fusion over the best channel).

WHAT IS OURS (modelling choices, documented as such)
  - The cue lists (a lower bound: a missed phrase means nothing happens) and the rules from deviations to cues:
    shorter AND quicker than usual -> hurried; an unusual late hour AND shorter or slower -> tired; flatter (no
    emoji / "!" unlike usual) or trailing off ("...") AND shorter -> SUPPORT of an upset cue only (alone it is no
    emotion, only "they write differently"); livelier than usual -> support of a happy cue only. Each with the
    confidences below.
  - The fusion: per cue kind a noisy-OR of the sources (1 - prod(1 - c)); a support counts only when another source
    gives that cue; upset and happy together damp each other (each times 1 - CONFLICT x the other); the main cue is
    the strongest. The words' own cues alone come out unchanged.
"""

from __future__ import annotations

import math
import re
import statistics
import time
from datetime import datetime
from typing import Any

from engine.core.i18n import mark
from engine.domains.everyday.presence import cue_words, register, tone

# (a) What happened to the person (one marked English list each; every catalog has its own phrases)
OUTCOME_BAD = mark("went badly|went wrong|went terribly|went really badly|didn't go well|did not go well|"
                   "didn't go as planned|i failed|i've failed|failed my|failed the exam|failed the test|didn't pass|"
                   "did not pass|got rejected|was rejected|turned me down|didn't get the job|did not get the job|"
                   "didn't get in|didn't make it|did not make it|got fired|was fired|been fired|laid off|lost my|"
                   "broke up|dumped me|fell through|messed up|screwed up|went with the other candidate|"
                   "went with another candidate|chose someone else|chose another candidate")
LOSS = mark("passed away|has died|died last|died this morning|died yesterday|died today|had to put down|"
            "be put down|be put to sleep|nothing more to be done|nothing more can be done|funeral")
OUTCOME_GOOD = mark("went well|went great|went really well|went fine|went better than|passed my exam|passed the exam|"
                    "passed my test|passed the test|passed my driving test|got the job|got accepted|been accepted|"
                    "was accepted|got the place|i won|we won|got promoted|got the promotion|nailed it|they said yes|"
                    "she said yes|he said yes")
COPING_LOW = mark("don't know what to do|dont know what to do|no idea what to do|nothing i can do|"
                  "there's nothing to do|can't do anything|cant do anything|i give up|i'm stuck|im stuck|third time|"
                  "again and again|hopeless|what's the point|whats the point")
COPING_HIGH = mark("i'll try again|ill try again|try again next|i can retake|i'll retake|ill retake|i'll fix it|"
                   "ill fix it|i have a plan|i'll manage|ill manage|no big deal|not a big deal|it happens|"
                   "next time will be better|i'll be fine|ill be fine")
SENTENCE = re.compile(r"(?<=[.!?;…])\s+|(?<=[。！？])|\n+")
QUESTION_END = ("?", "？")
# A negation right before a phrase (at most one word between) cancels it: "non è andata male", "no salió mal"
# (grammar, kept in code: the negators of the Latin and Cyrillic languages; Chinese / Japanese phrases carry their own)
# "No, I failed" is not a negation of "failed": a "no" followed by punctuation is an answer
NEGATED = re.compile(r"(?<!\w)(?:\w+n['’]t|not|never|non|mai|pas|no(?!\s*[,.;:!?])|nunca|nicht|nie|kein\w*|não|nao|не|ни)\W+(?:\w+\W+)?$",
                     re.IGNORECASE)

# (b) The text baseline
ELLIPSIS = re.compile(r"\.\.\.|…")
NUMBERS = ("words", "latency")
MARKS = ("emoji", "exclaim", "ellipsis")
LATENCY_MAX_S = 3600.0                   # a message later than this after the answer is a return, not a reply
MIN_SAMPLES = 8                          # the person's own messages needed before any deviation is read
RARE, USUAL = 0.15, 0.6
HOUR_SPAN = 2                            # hours either side of this message's hour that count as "the same time"
LATE_HOURS = tone.LATE_HOURS
DIFFERENCE = {"shorter": "shorter than usual", "longer": "longer than usual", "slower": "slower to reply than usual",
              "quicker": "quicker to reply than usual", "flatter": "flatter than usual (no emoji or \"!\")",
              "livelier": "livelier than usual", "trailing": "trailing off (\"...\"), unusual for them",
              "hour": "at an unusual hour for them"}
HURRIED_FROM_TEXT, TIRED_FROM_TEXT, SUPPORT = 0.4, 0.4, 0.3

# (c) The voice (presence.tone_from_voice: the last voice-tone reading of each person, in memory only)
VOICE_FRESH_S = 15 * 60.0
VOICE_CUE = 0.5
VOICE_TIRED = {"lower pitch", "quieter", "slower speech", "flatter intonation"}
CONFLICT = 0.5
MIN_CONFIDENCE = 0.2
_voice: dict[str, tuple[float, list[str]]] = {}


# -- (a) the outcome ---------------------------------------------------------------------------------------------------

def sentences(text: str) -> list[str]:
    return [part.strip() for part in SENTENCE.split(str(text or "")) if part and part.strip()]


def _said(key: str, sentence: str) -> bool:
    """A phrase of the cue list in the sentence that no negation right before it cancels."""
    return any(not NEGATED.search(sentence[:match.start()]) for match in cue_words.pattern(key).finditer(sentence))


def outcome_of(text: str) -> dict[str, Any]:
    """{"congruence": -1 | 0 | 1, "loss": bool, "coping": "low" | "high" | "", "sentences": [the reported ones]}."""
    bad, good, loss, found = 0, 0, False, []
    for sentence in sentences(text):
        if sentence.endswith(QUESTION_END):
            continue
        lost = _said(LOSS, sentence)
        if lost or _said(OUTCOME_BAD, sentence):
            bad, loss = bad + 1, loss or lost
            found.append(sentence)
        elif _said(OUTCOME_GOOD, sentence):
            good += 1
            found.append(sentence)
    coping = "low" if cue_words.search(COPING_LOW, text) else "high" if cue_words.search(COPING_HIGH, text) else ""
    return {"congruence": (good > 0 and not bad) - (bad > 0 and not good), "loss": bool(loss and not good),
            "coping": coping if bad else "", "sentences": found}


# -- (b) the text baseline ---------------------------------------------------------------------------------------------

def text_features(text: str, moment: datetime | None = None, latency_s: float | None = None) -> dict[str, Any]:
    """The features of a message (numbers and marks only, never its words)."""
    text = str(text or "")
    reply = latency_s is not None and 0 <= float(latency_s) <= LATENCY_MAX_S
    return {"words": round(math.log1p(register.words_of(text)), 3), "emoji": bool(register.EMOJI.search(text)),
            "exclaim": "!" in text or "！" in text, "ellipsis": bool(ELLIPSIS.search(text)),
            "hour": moment.hour if moment is not None else None,
            "latency": round(math.log1p(float(latency_s)), 3) if reply else None}


def _spread(values: list[float]) -> tuple[float, float] | None:
    if len(values) < MIN_SAMPLES:
        return None
    spread = statistics.stdev(values)
    return (statistics.fmean(values), spread) if spread > 0 else None


def _share(samples: list[dict], name: str) -> float:
    return sum(bool(item.get(name)) for item in samples) / len(samples)


def text_deviations(features: dict, samples: list[dict]) -> dict[str, Any]:
    """{"baseline_samples", "differences": [names of DIFFERENCE], "cues": {cue: confidence}} (see the docstring)."""
    samples = [item for item in samples if isinstance(item, dict)]
    if len(samples) < MIN_SAMPLES:
        return {"baseline_samples": len(samples), "differences": [], "cues": {}}
    found = []
    for name, (lower, higher) in (("words", ("shorter", "longer")), ("latency", ("quicker", "slower"))):
        known = _spread([float(item[name]) for item in samples if isinstance(item.get(name), (int, float))])
        if known is None or not isinstance(features.get(name), (int, float)):
            continue
        distance = (float(features[name]) - known[0]) / known[1]
        if abs(distance) > tone.CHANGE_SDS:
            found.append(higher if distance > 0 else lower)
    lively = [name for name in ("emoji", "exclaim") if features.get(name) and _share(samples, name) <= RARE]
    flat = [name for name in ("emoji", "exclaim") if not features.get(name) and _share(samples, name) >= USUAL]
    found += ["flatter"] if flat and not lively else ["livelier"] if lively and not flat else []
    if features.get("ellipsis") and _share(samples, "ellipsis") <= RARE:
        found.append("trailing")
    hour = features.get("hour")
    hours = [int(item["hour"]) for item in samples if isinstance(item.get("hour"), int)]
    if isinstance(hour, int) and len(hours) >= MIN_SAMPLES and \
            sum(min(abs(hour - other), 24 - abs(hour - other)) <= HOUR_SPAN for other in hours) / len(hours) <= RARE:
        found.append("hour")
    cues = {}
    if "shorter" in found and "quicker" in found:
        cues["hurried"] = HURRIED_FROM_TEXT
    if "hour" in found and hour in LATE_HOURS and ({"shorter", "slower"} & set(found)):
        cues["tired"] = TIRED_FROM_TEXT
    if "shorter" in found and ({"flatter", "trailing"} & set(found)):
        cues["upset_support"] = SUPPORT
    if "livelier" in found:
        cues["happy_support"] = SUPPORT
    return {"baseline_samples": len(samples), "differences": found, "cues": cues}


# -- (c) the voice and the fusion ----------------------------------------------------------------------------------

def voice_heard(user: str, reading: dict, at: float | None = None) -> None:
    """A voice-tone reading of the person (tone.voice_cues' result): only its "reads_as" labels kept, in memory."""
    labels = sorted({str(item.get("reads_as")) for item in reading.get("differences") or [] if item.get("reads_as")})
    _voice[str(user)] = (time.time() if at is None else float(at), labels)


def voice_now(user: str, now: float | None = None) -> dict[str, float]:
    """The voice's cues of the person if read in the last VOICE_FRESH_S ({} otherwise), as tone.voice_cues' style."""
    at, labels = _voice.get(str(user), (None, []))
    if at is None or (time.time() if now is None else now) - at > VOICE_FRESH_S:
        return {}
    if len(set(labels) & VOICE_TIRED) >= 2:
        return {"tired": VOICE_CUE}
    return {"hurried": VOICE_CUE} if "faster speech" in labels else {}


def fuse(sources: dict[str, dict[str, float]]) -> dict[str, Any]:
    """
    {"cues": {cue: confidence}, "main": cue | "", "confidence": float, "by": {cue: [sources]}} from
    {source: {cue: confidence}} (see WHAT IS OURS); "<cue>_support" entries only strengthen a cue another source gives.
    """
    direct: dict[str, list[tuple[str, float]]] = {}
    support: dict[str, list[tuple[str, float]]] = {}
    for source, cues in sources.items():
        for cue, value in (cues or {}).items():
            if value and float(value) > 0:
                target = support if cue.endswith("_support") else direct
                target.setdefault(cue.removesuffix("_support"), []).append((source, float(value)))
    fused, by = {}, {}
    for cue, found in direct.items():
        found = found + support.get(cue, [])
        fused[cue] = 1.0 - math.prod(1.0 - min(1.0, value) for _, value in found)
        by[cue] = sorted({source for source, _ in found})
    if "upset" in fused and "happy" in fused:
        upset, happy = fused["upset"], fused["happy"]
        fused["upset"], fused["happy"] = upset * (1 - CONFLICT * happy), happy * (1 - CONFLICT * upset)
    fused = {cue: round(value, 2) for cue, value in sorted(fused.items()) if value >= MIN_CONFIDENCE}
    main = max(sorted(fused), key=lambda cue: fused[cue]) if fused else ""
    return {"cues": fused, "main": main, "confidence": fused.get(main, 0.0),
            "by": {cue: by[cue] for cue in fused}}


__all__ = ["outcome_of", "text_features", "text_deviations", "voice_heard", "voice_now", "fuse", "DIFFERENCE",
           "OUTCOME_BAD", "OUTCOME_GOOD", "LOSS", "COPING_LOW", "COPING_HIGH", "MIN_SAMPLES"]
