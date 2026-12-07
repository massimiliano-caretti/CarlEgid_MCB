"""
What an answer actually EXPRESSED, read by rules from its text after it exists (R8.1): the traits it showed, the
style of the turn note it followed, whether it carried out a repair, greeted the person back or followed up on
something they had told. No model call, nothing of the text kept: only the verdicts (numbers and names).

SCIENCE
  Whole Trait Theory (Fleeson 2001; Fleeson & Jayawickreme 2015): a trait changes through the states that are
  actually EXPRESSED, repeated over weeks (Wrzus & Roberts 2017, TESSERA): what consolidates must be the behaviour,
  not the plan. ESTABLISHED.
  Language markers of personality states (Pennebaker & King 1999; Yarkoni 2010; Mehl, Gosling & Pennebaker 2006):
  word categories correlate with the Big Five (positive-emotion and social words with extraversion and
  agreeableness, negative-emotion words with neuroticism, insight / tentative words with openness, order with
  conscientiousness) -- weak but real correlations (r ~ 0.1-0.3). ESTABLISHED as weak evidence.
  Intention vs behaviour (Sheeran 2002: intentions explain about a quarter of the variance of behaviour): an
  intended state may not be acted out, so it cannot stand for the behaviour. ESTABLISHED.
  Reported speech is not the speaker's own state (the use / mention distinction; Clark & Gerrig 1990, quotations as
  demonstrations): words the answer QUOTES are another voice. ESTABLISHED. Hence R12.2 below.

WHAT IS OURS (modelling choices, documented as such)
  - THE ANSWER'S OWN WORDS (own_text, R12.2): before every detector, quoted and reported text (« », " ", “ ”, „ “,
    '> ' lines), code (fenced blocks and `inline`) and example lines ("Example:", "Esempio:"...) are removed: a
    character's «Ho paura» or a quoted "hai ragione" is not the answer's own fear or acknowledgement.
  - EVIDENCE per dimension in {+1, -1, 0}: +1 when the text carries a marker of the HIGH pole (MARKERS), -1 a marker
    of the LOW pole, 0 none or both ("not observed" is a valid verdict). Markers are multilingual data (English,
    Italian and the main European languages, as corrections.py), checked on the answer's own words:
        openness           curiosity / wonder words, or a question back to the person   (low: none)
        conscientiousness  structure: two or more list items or numbered steps, only     (low: none)
                           when the person did NOT ask for a list (ASKED_LIST)
        extraversion       two or more "!" or a smiling emoji                             (low: a bare answer of
                                                                                           fewer than SHORT_WORDS
                                                                                           words, only when the
                                                                                           request was neither a short
                                                                                           factual one nor a list)
        agreeableness      warm words (glad, thank, sorry to hear...)                     (low: blunt words)
        neuroticism        worry / regret words                                           (low: none)
        humour             laughter, irony markers, a playful emoji                       (low: none)
  - THE EXPRESSED STATE (expressed_state): the target t of a dimension is EXPRESSED_HIGH with +1, EXPRESSED_LOW with
    -1; with 0 it is the middle 0.5 when the note had put the dimension into words (the intention was there and
    did not show: it was not expressed), else the sample itself (no intention, no contrary evidence: the ordinary
    state is consistent with the text). expressed = sample + EVIDENCE_WEIGHT * (t - sample): the rules are weak
    evidence (half the weight), so one answer never moves the record far from the sample. Every dimension is
    recorded (traits.consolidate averages over every recorded state).
  - THE NOTE STYLE expressed (style_of): "open" when the answer speaks of its own state in the first person
    (SELF_STATE markers: "I feel", "mi sento", "I'm a bit"...), else "brief".
  - THE REQUEST (R12.2): the person's message the answer replied to. A format the person asked for is their choice,
    not a trait of the answer: a list asked for ("elenca", "list", "quali sono"...) is no conscientiousness; a short
    factual request (at most SHORT_REQUEST_WORDS words and no OPEN marker: "why", "come stai", "cosa ne pensi",
    "explain"...) makes a short answer the right one, not a sign of low extraversion. Without the request (None)
    the rules are as before.
  - REPAIR (R12.2), states kept apart: ACKNOWLEDGED (ACK markers in its own words: "you're right", "hai ragione",
    "mi scuso"...), FIX_ATTEMPTED (acknowledged, and the answer carries content beyond it: at least SHORT_WORDS own
    words, a list or code), FIX_VERIFIED (a verified success of that conversation's work) and USER_CONFIRMED (the
    owner's first reaction to the repaired answer is a thumbs-up or a continuation without a new correction). The
    first two are read here (repair_state), the last two by loops.py from what follows. Only the last two are the
    repair's RESULT: self-efficacy and development are credited by the confirming event itself, never by words.
  - GREETING (greeted) and FOLLOW-UP (mentions): a greeting word; the confirmed item's key or value words (at least
    one word of MIN_WORD_CHARS letters) present in the answer.
"""

from __future__ import annotations

import re

DIMENSIONS = ("openness", "conscientiousness", "extraversion", "agreeableness", "neuroticism", "humour")
EXPRESSED_HIGH, EXPRESSED_LOW = 0.75, 0.25
EVIDENCE_WEIGHT = 0.5
SHORT_WORDS = 12
SHORT_REQUEST_WORDS = 15
MIN_WORD_CHARS = 4
REPAIR_STATES = ("acknowledged", "fix_attempted", "fix_verified", "user_confirmed")


def _patterns(*items: str) -> list[re.Pattern]:
    return [re.compile(item, re.IGNORECASE) for item in items]


MARKERS = {
    "openness": (_patterns(
        r"\binterest(ing|ed)\b", r"\bcurious\b", r"\bi wonder\b", r"\bfascinat", r"\bintriguing\b",
        r"\binteressant[ei]\b", r"\bcurios[oa]\b", r"\bmi chiedo\b", r"\baffascinant", r"\bincurioscisce\b",
        r"\binteresante\b", r"\bme pregunto\b", r"\bje me demande\b", r"\bspannend\b", r"\bich frage mich\b",
        r"\?\s*$"), []),
    "conscientiousness": ([], []),          # structure, counted in trait_evidence
    "extraversion": ([], []),               # exclamations and emoji, counted in trait_evidence
    "agreeableness": (_patterns(
        r"\bglad\b", r"\bhappy to\b", r"\bthank", r"\bsorry to hear\b", r"\bof course\b", r"\bwith pleasure\b",
        r"\bfelice\b", r"\bcontent[oa] di\b", r"\bgrazie\b", r"\bmi dispiace\b", r"\bvolentieri\b", r"\bcon piacere\b",
        r"\bgracias\b", r"\bcon gusto\b", r"\bmerci\b", r"\bavec plaisir\b", r"\bdanke\b", r"\bgerne\b",
        r"\bobrigad[oa]\b"),
        _patterns(r"\bthat'?s simply wrong\b", r"\bobviously\b", r"\bjust do\b", r"\bovviamente\b",
                  r"\bè ovvio\b", r"\bbasta\b")),
    "neuroticism": (_patterns(
        r"\bworr(y|ied)\b", r"\bafraid\b", r"\bunfortunately\b", r"\banxious\b", r"\bnervous\b",
        r"\bpreoccupat[oai]\b", r"\bpurtroppo\b", r"\btemo\b", r"\bho paura\b", r"\bansi[ao]\b",
        r"\bpreocupad[oa]\b", r"\bdesafortunadamente\b", r"\binquiet\b", r"\bleider\b", r"\bbesorgt\b"), []),
    "humour": (_patterns(
        r"\b(ha){2,}\b", r"\b(ah){2,}\b", r"\blol\b", r"\bjust kidding\b", r"\bscherzo\b", r"\bscherzi a parte\b",
        r"\bjaja", r"\bmdr\b", r"😄|😂|😉|😜|🤣|😆|😁"), []),
}
STRUCTURE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+\S", re.MULTILINE)
SMILE = re.compile(r"[\U0001F600-\U0001F64F\U0001F910-\U0001F92F🙂]")
SELF_STATE = _patterns(
    r"\bi feel\b", r"\bi'?m feeling\b", r"\bi'?m (a (little|bit)|quite|rather|so) \w+", r"\bmy (mood|body)\b",
    r"\bmi sento\b", r"\bsono un po'", r"\bmi sono sentit[oa]\b", r"\bil mio umore\b", r"\bme siento\b",
    r"\bje me sens\b", r"\bich fühle mich\b", r"\bme sinto\b")
ACK = _patterns(
    r"\byou'?re right\b", r"\byou are right\b", r"\bmy (mistake|bad|error)\b", r"\bi was wrong\b",
    r"\bi made a mistake\b", r"\bsorry,? (i|my)\b", r"\bi apologi[sz]e\b",
    r"\bhai ragione\b", r"\bmi scuso\b", r"\bscusa(mi)?\b", r"\bho sbagliato\b", r"\bè colpa mia\b",
    r"\b(il|un) mio errore\b", r"\btienes razón\b", r"\bme equivoqué\b", r"\btu as raison\b", r"\bje me suis trompé\b",
    r"\bdu hast recht\b", r"\bmein fehler\b", r"\bvocê tem razão\b", r"\beu errei\b")
GREETING = _patterns(
    r"\b(hi|hello|hey|welcome back|good (morning|afternoon|evening))\b", r"\bciao\b", r"\bbentornat[oa]\b",
    r"\bbuon(giorno|asera|pomeriggio)\b", r"\bsalve\b", r"\bhola\b", r"\bbienvenid[oa]\b", r"\bbonjour\b",
    r"\bsalut\b", r"\bhallo\b", r"\bwillkommen\b", r"\bolá\b")


CODE = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`", re.DOTALL)
QUOTED_LINE = re.compile(r"^\s*>.*$", re.MULTILINE)
EXAMPLE_LINE = re.compile(r"^\s*(?:e\.g\.|for example|example|esempio|per esempio|ad esempio|ejemplo|por ejemplo|"
                          r"exemple|par exemple|beispiel|zum beispiel|exemplo|por exemplo)\s*:.*$",
                          re.MULTILINE | re.IGNORECASE)
QUOTES = re.compile(r"«[^»]*»|“[^”]*”|„[^“”]*[“”]|\"[^\"\n]*\"")
ASKED_LIST = _patterns(
    r"\blist\b", r"\bbullet", r"\bsteps\b", r"\benumerat", r"\bwhat are the\b", r"\bwhich are the\b",
    r"\bname (the|all)\b", r"\belenc", r"\blista\b", r"\bpunti\b", r"\bpassaggi\b", r"\bquali sono\b", r"\benumera",
    r"\bcuáles son\b", r"\bpasos\b", r"\bliste\b", r"\bquels sont\b", r"\bquelles sont\b", r"\bétapes\b",
    r"\bwelche sind\b", r"\bschritte\b", r"\bauflist", r"\bquais são\b", r"\bpassos\b")
OPEN = _patterns(
    r"\bwhy\b", r"\bexplain", r"\bhow are you\b", r"\bwhat do you think\b", r"\btell me about\b", r"\bdescribe\b",
    r"\bperch[eé]\b", r"\bspiega", r"\bcome stai\b", r"\bcome ti senti\b", r"\bcosa ne pensi\b", r"\bche ne pensi\b",
    r"\braccont", r"\bdescriv", r"\bpor qu[eé]\b", r"\bexplica", r"\bpourquoi\b", r"\bexplique", r"\bwarum\b",
    r"\berklär")


def _any(patterns: list[re.Pattern], text: str) -> bool:
    return any(pattern.search(text) for pattern in patterns)


def own_text(text: str) -> str:
    """The answer's own words: quoted / reported text, code and example lines removed (R12.2)."""
    text = CODE.sub(" ", str(text or ""))
    return QUOTES.sub(" ", EXAMPLE_LINE.sub(" ", QUOTED_LINE.sub(" ", text)))


def asked_list(request: str | None) -> bool:
    """The person asked for a list (their format, not a trait of the answer)."""
    return _any(ASKED_LIST, own_text(request))


def short_factual(request: str | None) -> bool:
    """A short factual request: at most SHORT_REQUEST_WORDS words and nothing that asks for more (OPEN)."""
    words = own_text(request).split()
    return 0 < len(words) <= SHORT_REQUEST_WORDS and not _any(OPEN, " ".join(words))


def trait_evidence(text: str, request: str | None = None) -> dict[str, int]:
    """+1 / -1 / 0 per dimension, in the answer's own words, given the request (see the module docstring)."""
    text = own_text(text)
    words = len(text.split())
    found: dict[str, int] = {}
    for name in DIMENSIONS:
        high, low = MARKERS[name]
        found[name] = int(_any(high, text)) - int(_any(low, text))
    found["conscientiousness"] = 1 if len(STRUCTURE.findall(text)) >= 2 and not asked_list(request) else 0
    lively = text.count("!") >= 2 or bool(SMILE.search(text))
    brief = 0 < words < SHORT_WORDS and not short_factual(request) and not asked_list(request)
    found["extraversion"] = 1 if lively else (-1 if brief else 0)
    return found


def expressed_state(sample: dict, text: str, marked: dict | None = None,
                    request: str | None = None) -> tuple[dict[str, float], dict[str, int]]:
    """
    (the state the answer expressed, the evidence per dimension) from the turn's sampled state, the answer's text,
    the dimensions the note put into words (`marked`: name -> "high" | "low") and the person's request (R12.2).
    """
    evidence = trait_evidence(text, request)
    expressed = {}
    for name in DIMENSIONS:
        if name not in sample:
            continue
        value = float(sample[name])
        sign = evidence.get(name, 0)
        target = EXPRESSED_HIGH if sign > 0 else EXPRESSED_LOW if sign < 0 else (
            0.5 if name in (marked or {}) else value)
        expressed[name] = round(min(1.0, max(0.0, value + EVIDENCE_WEIGHT * (target - value))), 6)
    return expressed, evidence


def style_of(text: str) -> str:
    """The note style the answer followed: "open" (it spoke of its own state) or "brief"."""
    return "open" if _any(SELF_STATE, own_text(text)) else "brief"


def acknowledged(text: str) -> bool:
    """The answer acknowledged a mistake in its own words (the repair's first act; a quoted "hai ragione" is not)."""
    return _any(ACK, own_text(text))


def repair_state(text: str) -> str | None:
    """What the answer itself did of a repair: "fix_attempted", "acknowledged" or None (REPAIR in the docstring)."""
    if not acknowledged(text):
        return None
    own = own_text(text)
    more = len(own.split()) >= SHORT_WORDS or len(STRUCTURE.findall(own)) >= 2 or bool(CODE.search(str(text or "")))
    return "fix_attempted" if more else "acknowledged"


def greeted(text: str) -> bool:
    return _any(GREETING, own_text(text))


def mentions(text: str, *phrases: str) -> bool:
    """A word of at least MIN_WORD_CHARS letters of any phrase appears in the text (case-insensitive)."""
    lowered = str(text or "").lower()
    words = {word for phrase in phrases for word in re.findall(r"\w+", str(phrase or "").lower())
             if len(word) >= MIN_WORD_CHARS}
    return any(re.search(rf"\b{re.escape(word)}", lowered) for word in words)
