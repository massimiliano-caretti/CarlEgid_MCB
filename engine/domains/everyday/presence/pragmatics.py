"""
Everyday speech understood by fast rules (Italian + English), before any model is involved.

analyse(text) finds the cues a listener uses to understand what is MEANT, not only what is said (only in what the
user says in their own voice: quoted text, code and the text of a task such as "traduci: it is cold" are not read):

  self_correction   "alle 7, no aspetta, alle 8" / "call Marco, I mean Luca": what follows the marker replaces what
                    came just before it; the corrected request is computed (anchor word, else the same number of words)
  unfinished        a sentence cut off ("..." or ending on "and", "perché", "with"): ask how it goes on, never guess
  reference         "quello di prima", "the one from before", "come l'altra volta": something said earlier; resolved
                    from the diary of the day when possible, otherwise ask which one
  implied_request   "fa freddo qui" / "it's dark in here": an indirect request; OFFER the action (raise the heating,
                    turn on a light), never act on a device without the user's OK
  irony             "sì, come no", "oh great", "/s": the literal meaning may be the opposite; low confidence
  topic_change      "comunque", "by the way", "cambiando discorso": do not carry the previous topic over
  hesitation        "ehm", "boh", "non so se": the user is unsure; keep it simple and check

Each cue has a confidence (rules only: a fixed value per rule, documented next to it). `ask` is True when the request
cannot be answered safely without a question (an unfinished sentence, an unresolved reference, a likely irony); the
suggested questions are in English (the model answers in the user's language).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from engine.core.i18n import mark
from engine.domains.everyday.presence import cue_words

SELF_CORRECTION, UNFINISHED, REFERENCE, IMPLIED, IRONY, TOPIC_CHANGE, HESITATION = (
    "self_correction", "unfinished", "reference", "implied_request", "irony", "topic_change", "hesitation")
KINDS = (SELF_CORRECTION, UNFINISHED, REFERENCE, IMPLIED, IRONY, TOPIC_CHANGE, HESITATION)

# A correction marker between commas / dashes / dots, or at the start of a clause
# "volevo dire", "intendevo", "i mean(t)" only after punctuation or at the start: mid-sentence they are ordinary
# words ("Ti volevo dire una cosa", "Non intendevo offenderti": review 2026-10-29)
CORRECTION = re.compile(
    r"(?:(?:^|[,;.!?\-–—]\s*)(no\s+aspetta|no\s+scusa|anzi|cioè\s+no|volevo\s+dire|intendevo|no\s+wait|wait\s+no|"
    r"i\s+mean|i\s+meant|sorry,?\s+i\s+meant|scratch\s+that|actually\s+no|no\s+sorry)"
    r"|\s(no\s+aspetta|no\s+scusa|anzi|cioè\s+no|no\s+wait|wait\s+no|sorry,?\s+i\s+meant|scratch\s+that|"
    r"actually\s+no|no\s+sorry))"
    r"(?:\s*[,:.\-–—]\s*|\s+)", re.IGNORECASE)

TRAILING_WORDS = {
    # Italian conjunctions / prepositions / articles that do not end a sentence
    "e", "ed", "ma", "però", "perché", "quindi", "allora", "o", "oppure", "che", "di", "a", "da", "in", "con", "su",
    "per", "tra", "fra", "il", "lo", "la", "i", "gli", "le", "un", "uno", "una", "del", "della", "al", "alla", "se",
    "come", "quando", "mentre", "cioè",
    # English
    "and", "but", "because", "so", "or", "the", "an", "to", "with", "of", "for", "on", "at", "if",
    "when", "while", "that", "my", "your",
}

REFERENCES = re.compile(
    r"\b(quell[oa]\s+di\s+prima|quell[ie]\s+di\s+prima|quello\s+che\s+(?:ti\s+)?(?:ho|hai)\s+detto|"
    r"la\s+cosa\s+di\s+prima|come\s+l'altra\s+volta|come\s+ieri|come\s+stamattina|il\s+solito|la\s+solita|"
    r"lo\s+stesso\s+di\s+prima|quella\s+cosa|"
    r"the\s+one\s+from\s+before|the\s+ones\s+from\s+before|what\s+i\s+(?:told|said\s+to)\s+you|"
    r"like\s+last\s+time|same\s+as\s+(?:yesterday|before|this\s+morning)|the\s+usual|that\s+thing\s+from\s+before|"
    r"the\s+thing\s+we\s+(?:talked|spoke)\s+about)\b", re.IGNORECASE)

# Implied requests: (pattern, need, the action to OFFER, Home Assistant domain or "" when no device is involved)
IMPLIED_RULES: tuple[tuple[re.Pattern, str, str, str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), need, offer, domain) for pattern, need, offer, domain in (
        (r"\b(fa\s+(?:un\s+)?freddo|ho\s+freddo|che\s+freddo|si\s+gela|sto\s+gelando|"
         r"it(?:'?s|\s+is)\s+(?:so\s+|really\s+)?(?:cold|freezing|chilly)|i(?:'?m|\s+am)\s+(?:so\s+)?(?:cold|freezing))\b",
         "cold", "raise the heating or close a window", "climate"),
        (r"\b(fa\s+(?:un\s+)?caldo|ho\s+caldo|che\s+caldo|si\s+soffoca|si\s+muore\s+di\s+caldo|"
         r"it(?:'?s|\s+is)\s+(?:so\s+|really\s+)?(?:hot|boiling|stuffy)|i(?:'?m|\s+am)\s+(?:so\s+)?hot)\b",
         "hot", "lower the heating, turn on the air conditioning or open a window", "climate"),
        # "I can't see" only as a whole remark ("I can't see why the test fails" is not about light)
        (r"\b(è\s+buio|e'\s+buio|non\s+(?:ci\s+)?vedo\s+niente|it(?:'?s|\s+is)\s+(?:so\s+|too\s+)?dark|"
         r"i\s+can'?t\s+see(?:\s+(?:anything|a\s+thing))?(?:\s+(?:in\s+)?here)?(?=\s*(?:[.!,;]|$)))",
         "dark", "turn on a light", "light"),
        (r"\b(c'è\s+troppa\s+luce|troppa\s+luce|mi\s+abbaglia|it(?:'?s|\s+is)\s+too\s+bright|too\s+much\s+light)\b",
         "bright", "dim the lights or lower the blinds", "cover"),
        (r"\b(che\s+rumore|troppo\s+rumore|c'è\s+(?:troppo\s+)?rumore|è\s+troppo\s+alto|"
         r"it(?:'?s|\s+is)\s+(?:too\s+)?(?:loud|noisy)|too\s+much\s+noise)\b",
         "noise", "lower the volume or find the source of the noise", "media_player"),
        (r"\b(ho\s+fame|che\s+fame|i(?:'?m|\s+am)\s+(?:so\s+)?(?:hungry|starving))\b",
         "hungry", "suggest something to eat or a quick recipe", ""),
        (r"\b(ho\s+sete|i(?:'?m|\s+am)\s+thirsty)\b", "thirsty", "remind them to drink some water", ""),
        (r"\b(sono\s+(?:stanc[oa]|distrutt[oa]|cott[oa])|che\s+stanchezza|ho\s+sonno|"
         r"i(?:'?m|\s+am)\s+(?:so\s+)?(?:tired|exhausted|sleepy|worn\s+out))\b",
         "tired", "suggest a break or keep things short", ""),
        (r"\b(si\s+è\s+fatto\s+tardi|è\s+tardi|sono\s+in\s+ritardo|it(?:'?s|\s+is)\s+(?:getting\s+)?late|i(?:'?m|\s+am)\s+late|"
         r"i(?:'?m|\s+am)\s+running\s+late)\b",
         "late", "check the time and the next commitment", ""),
        (r"\b(mi\s+annoio|che\s+noia|i(?:'?m|\s+am)\s+bored)\b", "bored", "suggest something to do", ""),
    ))

IRONY_PATTERN = re.compile(
    r"(\bsì,?\s+come\s+no\b|\bcerto,?\s+come\s+no\b|\bgrazie\s+tante\b|\bma\s+che\s+bello\b.*\b(?:pure|anche)\b|"
    r"\bproprio\s+quello\s+che\s+(?:ci\s+voleva|mi\s+serviva)\b|\bci\s+mancava\s+solo\b|"
    r"\byeah,?\s+right\b|\boh,?\s+(?:great|wonderful|perfect|fantastic)\b|\bjust\s+what\s+i\s+needed\b|"
    r"(?:^|\s)/s\b)", re.IGNORECASE)          # never "as if" / "thanks a lot": mostly literal
# R15.10: the commonest ironic phrases of every interface language (a marked English list, each catalog's own
# phrases: cue_words.py); the pattern above keeps the Italian / English forms with their punctuation
IRONY_CUES = mark("yeah right|oh great|oh wonderful|oh perfect|oh fantastic|just what i needed|exactly what i needed")
IRONY_QUESTION = "Are you being ironic, or do you mean it?"   # R29.4 (irony_context.py) asks it only when needed

TOPIC_PATTERN = re.compile(
    r"^\s*(comunque|cambiando\s+(?:discorso|argomento)|a\s+proposito|senti,?\s+una\s+cosa|altra\s+cosa|"
    r"by\s+the\s+way|anyway|on\s+another\s+note|changing\s+the\s+subject|another\s+thing)\b", re.IGNORECASE)

HESITATION_PATTERN = re.compile(
    r"\b(ehm+|uhm+|mmh+|boh|non\s+so\s+se|forse|magari|non\s+saprei|i\s+don'?t\s+know|maybe|not\s+sure|i\s+guess)\b",
    re.IGNORECASE)

# Confidence of each rule (fixed values: rules, not a statistical model; the dialogue set measures them)
CONFIDENCE = {SELF_CORRECTION: 0.8, UNFINISHED: 0.7, REFERENCE: 0.75, IMPLIED: 0.7, IRONY: 0.45, TOPIC_CHANGE: 0.8,
              HESITATION: 0.5}
AMBIGUOUS_CORRECTION = re.compile(r"^\s*anzi\b", re.IGNORECASE)    # "anzi" also means "on the contrary"


# Text the user did not say in their own voice: quoted, in code, or handed over for a task ("traduci: it is cold",
# "correct this: ...", "> quoted line"). Its words are never read as the user's cues
QUOTED = re.compile(r"```.*?```|`[^`\n]*`|\"[^\"\n]*\"|“[^”\n]*”|«[^»\n]*»|^\s*>.*$", re.MULTILINE | re.DOTALL)
TASK_ON_TEXT = re.compile(
    r"^\s*(?:traduci|tradurre|traduzione|translate|translation|correggi|corregge|riscrivi|rewrite|parafrasa|"
    r"paraphrase|riassumi|summari[sz]e|proofread|spell[\s-]?check|cosa\s+significa|what\s+does)\b[^:\n]*[:\n]",
    re.IGNORECASE)


def spoken_part(text: str) -> str:
    """The part of a message the user says in their own voice (quotes, code and the text of a task removed)."""
    task = TASK_ON_TEXT.match(text)
    if task:
        text = text[:task.end()]
    return QUOTED.sub(" ", text)


@dataclass
class Cue:
    kind: str
    span: str                                  # the words that triggered it
    hint: str                                  # what to do with it (English, for the model)
    confidence: float
    data: dict = field(default_factory=dict)


@dataclass
class Analysis:
    text: str
    cues: list[Cue] = field(default_factory=list)
    corrected_text: str = ""                   # the request with the self-corrections applied ("" = unchanged)
    ask: bool = False                          # unsure: ask instead of guessing
    questions: list[str] = field(default_factory=list)

    def kinds(self) -> list[str]:
        return [cue.kind for cue in self.cues]

    def to_dict(self) -> dict:
        return {"text": self.text, "cues": [asdict(cue) for cue in self.cues],
                "corrected_text": self.corrected_text, "ask": self.ask, "questions": self.questions}


def _words(text: str) -> list[str]:
    return re.findall(r"[\wàèéìòóùç']+", text.lower())


def apply_correction(before: str, after: str) -> tuple[str, float]:
    """
    (corrected text, confidence) of "<before> <marker> <after>": the first word of `after` found again in `before`
    anchors the replacement ("alle 7 ... alle 8" -> "alle 8"); otherwise `after` replaces as many final words of
    `before` as it has (at most 2: "chiama Marco, anzi Luca" -> "chiama Luca"), else the whole clause.
    """
    before, after = before.strip(" ,;:-–—"), after.strip(" ,;:-–—.")
    if not after:
        return before, 0.4
    if not before:
        return after, CONFIDENCE[SELF_CORRECTION]
    tokens = before.split()
    first = _words(after.split()[0])
    anchor = first[0] if first else ""
    for index in range(len(tokens) - 1, -1, -1):
        if anchor and _words(tokens[index])[:1] == [anchor]:
            return " ".join(tokens[:index] + [after]), CONFIDENCE[SELF_CORRECTION]
    size = len(after.split())
    if size <= 2 and len(tokens) > size:
        return " ".join(tokens[:-size] + [after]), 0.6
    return after, 0.5


def _self_correction(text: str) -> tuple[Cue | None, str]:
    matches = list(CORRECTION.finditer(text))
    if not matches:
        return None, ""
    corrected = text
    confidence = CONFIDENCE[SELF_CORRECTION]
    marker = ""
    # Apply the corrections from the last one back: each replaces what came just before it
    for match in reversed(matches):
        start, end = match.span(1)
        marker = match.group(1) or match.group(2)
        before, after = corrected[:start], corrected[end:]
        replaced, value = apply_correction(before, after)
        corrected, confidence = replaced, min(confidence, value)
    if AMBIGUOUS_CORRECTION.match(marker) and len(matches) == 1:
        confidence = min(confidence, 0.55)
    corrected = " ".join(corrected.split())
    hint = (f'The user corrected themselves ("{marker}"): answer the corrected request "{corrected}", not the part '
            "they took back.")
    return Cue(SELF_CORRECTION, marker, hint, round(confidence, 2), {"corrected": corrected}), corrected


def _unfinished(text: str) -> Cue | None:
    stripped = text.rstrip()
    if not stripped:
        return None
    if stripped.endswith(("...", "…")) or stripped.endswith((" -", "—", "–")):
        span = stripped[-3:]
    else:
        if stripped[-1] in ".!?)\"'":
            return None
        last = _words(stripped)[-1:] or [""]
        if last[0] not in TRAILING_WORDS or len(_words(stripped)) < 2:
            return None
        span = last[0]
    return Cue(UNFINISHED, span, "The sentence seems cut off: ask how it goes on instead of guessing the end.",
               CONFIDENCE[UNFINISHED])


def analyse(text: str, recent_topics: list[str] | None = None) -> Analysis:
    """The cues of one message. recent_topics (newest first, from the diary of the day) resolve references."""
    text = str(text or "")
    analysis = Analysis(text)
    spoken = spoken_part(text)
    if spoken == text:                           # quoted / handed-over text is never "corrected" nor "unfinished"
        cue, corrected = _self_correction(text)
        if cue is not None:
            analysis.cues.append(cue)
            analysis.corrected_text = corrected
        unfinished = _unfinished(corrected or text)
        if unfinished is not None:
            analysis.cues.append(unfinished)
            analysis.ask = True
            analysis.questions.append("It sounds like you did not finish: what did you want to add?")
    text = spoken
    for match in REFERENCES.finditer(text):
        topics = [topic for topic in (recent_topics or []) if topic][:3]
        if topics:
            hint = (f'"{match.group(1)}" refers to something said earlier: most likely {", ".join(topics)} (from '
                    "today's talk); if it does not fit, ask.")
            analysis.cues.append(Cue(REFERENCE, match.group(1), hint, CONFIDENCE[REFERENCE], {"candidates": topics}))
        else:
            analysis.cues.append(Cue(REFERENCE, match.group(1), f'"{match.group(1)}" refers to something said '
                                     "earlier that is not in this conversation: ask which one.", 0.5))
            analysis.ask = True
            analysis.questions.append(f'Which one do you mean by "{match.group(1)}"?')
        break
    for pattern, need, offer, domain in IMPLIED_RULES:
        match = pattern.search(text)
        if match:
            device = f" (a {domain} device: never switch it without the user's OK)" if domain else ""
            analysis.cues.append(Cue(IMPLIED, match.group(1), f'Probably an indirect request ({need}): offer to '
                                     f"{offer}{device}; do not act by yourself.", CONFIDENCE[IMPLIED],
                                     {"need": need, "offer": offer, "domain": domain}))
    match = IRONY_PATTERN.search(text) or cue_words.pattern(IRONY_CUES).search(text)
    if match:
        analysis.cues.append(Cue(IRONY, (match.group(1) if match.re is IRONY_PATTERN else match.group(0)).strip(), "Possibly ironic: the literal meaning may be the "
                                 "opposite; if the answer depends on it, ask lightly.", CONFIDENCE[IRONY]))
        analysis.ask = True
        analysis.questions.append(IRONY_QUESTION)
    match = TOPIC_PATTERN.search(text)
    if match:
        analysis.cues.append(Cue(TOPIC_CHANGE, match.group(1), "The topic changes here: do not carry the previous "
                                 "one over.", CONFIDENCE[TOPIC_CHANGE]))
    match = HESITATION_PATTERN.search(text)
    if match:
        analysis.cues.append(Cue(HESITATION, match.group(1), "The user is unsure: keep it simple and check what "
                                 "they need.", CONFIDENCE[HESITATION]))
    return analysis


def note_lines(analysis: Analysis) -> list[str]:
    """The cues as lines of the "here and now" note (empty when nothing was found)."""
    lines = [f"- {cue.hint}" for cue in analysis.cues]
    if analysis.ask and analysis.questions:
        lines.append("- When unsure, ask (for example: " + " / ".join(analysis.questions[:2]) + ")")
    return lines
