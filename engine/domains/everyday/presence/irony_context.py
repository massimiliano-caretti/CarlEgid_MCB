"""
An irony read from its context (TODO_LIST R29.1-R29.4; personality.irony_context with one switch per rule, all OFF by
default): pragmatics.py's fixed phrases ("sì, come no", "oh great") are one rule among four, each with a confidence of
its own, fused into ONE reading that replaces the fixed cue and its single CONFIDENCE[IRONY] in the "here and now"
note. Rules only, no model call; pure except read_context (the chat's last messages and today's diary, read-only).

THE RULES (each a theory; the cue lists are irony_words.py, every language through the catalogs)
  fixed        R15.10's phrases (pragmatics.IRONY_PATTERN / IRONY_CUES): FIXED_C, as before.
  expectation  R29.1, Utsumi 2000 (the implicit display theory): an ironic utterance shows an "ironic environment" --
               the speaker EXPECTED something (a forecast or a plan they told, a hope: irony_words.FORECAST,
               emotion_causes.WISH; "I was really hoping": emotion_causes.DESIRE_MISSED), the expectation FAILED
               (person_reading.outcome_of a bad outcome, a negative situation) and the remark is pragmatically
               INSINCERE (a positive evaluation ABOUT the failure -- in its sentence, or a short remark of its own
               beside it: contrast() -- or a fixed ironic phrase). All three: EXPECTATION_C; + ALLUSION_BONUS
               when the remark alludes to the expectation (the expectation in the same message, or a told one sharing
               a stem with it).
  sarcasm      R29.2, Riloff et al. 2013 (sarcasm as a contrast between positive sentiment and a negative situation):
               a positive phrase not negated ABOUT a negative situation of the same message (contrast(): one sentence,
               or a short remark beside it; SARCASM_C, + ORDER_BONUS when the positive comes first, Riloff's order) or, for a short remark, of today's diary (DAY_C).
               A good outcome reported in the same message halves it (they may simply mean it).
  echo         R29.3, Sperber & Wilson 1981 / Wilson & Sperber 1992 (irony as echoic mention): the remark repeats
               something said earlier, to dissociate from it -- an echo marker ("dicevi", "you said") or a quotation
               whose words (at least ECHO_SHARED stems) were said earlier in the chat or today (by them or by her);
               dissociation: the situation now failed, a fixed ironic phrase, or the echo is of a forecast with its
               marker (positive words alone are not: warm talk is full of them; a bare quotation needs QUOTE_WORDS) (ECHO_C + ECHO_BONUS when the echoed line was a forecast). A quoted forecast with its marker
               and no earlier line is an attributed thought ("«sarà una passeggiata», dicevi"): ATTRIBUTED_C.
  THE READING  R29.4: a noisy-OR of the rules that fired (1 - prod(1 - c)); never on a loss told (a grief read as a
               joke is the worst error). From MIN_READING it replaces the fixed cue: from ASK_HIGH "most likely
               ironic: answer what they mean"; between ASK_LOW and ASK_HIGH the light question "are you being
               ironic?" ONLY when the answer depends on it (a go-ahead, irony_words.DEPENDS, or a question), else
               "answer so that it fits either way". With the context rules off, only the fixed rule reads.

WHAT IS OURS: the confidences (fixed values of rules, to be measured by R29.11 on the R29.10 datasets), the stems
(the first STEM letters of a content word, CJK in two-character pieces) and the windows (HISTORY messages of the
chat, DAY_ENTRIES of today's diary). Off (personality.irony_context false): nothing here runs, the note byte-identical.
"""

from __future__ import annotations

import logging
import math
import re
from functools import lru_cache
from typing import Any

from engine.core.service_views import ChatPresence, SettingsView
from engine.domains.everyday.presence import cue_words, emotion_causes, irony_words, person_reading, pragmatics

logger = logging.getLogger(__name__)

SETTING = "irony_context"
FIXED, EXPECTATION, SARCASM, ECHO = "fixed", "expectation", "sarcasm", "echo"
RULES = (FIXED, EXPECTATION, SARCASM, ECHO)
SETTINGS = {EXPECTATION: "irony_expectation", SARCASM: "irony_sarcasm", ECHO: "irony_echo"}
FIXED_C = pragmatics.CONFIDENCE[pragmatics.IRONY]
EXPECTATION_C, ALLUSION_BONUS = 0.5, 0.15
SARCASM_C, ORDER_BONUS, DAY_C, GOOD_DAMP = 0.55, 0.1, 0.4, 0.5
ECHO_C, ECHO_BONUS, ATTRIBUTED_C, ECHO_SHARED, QUOTE_WORDS = 0.45, 0.15, 0.4, 2, 3
MIN_READING, ASK_LOW, ASK_HIGH = 0.35, 0.4, 0.7
HISTORY, DAY_ENTRIES, SHORT_WORDS, REMARK_WORDS, STEM = 12, 8, 8, 4, 5
WHY = {FIXED: "a phrase often meant ironically", EXPECTATION: "a positive remark on something that did not go as "
       "they expected", SARCASM: "nice words about a nuisance", ECHO: "it echoes something said earlier, to distance "
       "from it"}
HIGH = "Most likely ironic ({why}; confidence {c:.2f}): answer what they mean, not the literal words; no need to ask."
ASK = "Possibly ironic ({why}; confidence {c:.2f}) and your answer depends on it: ask lightly whether they mean it."
SOFT = ("Possibly ironic ({why}; confidence {c:.2f}): the literal meaning may be the opposite; answer so that it fits "
        "either way.")
TOKEN = re.compile(r"[^\W\d_]+")
CJK = re.compile(r"[぀-ヿ㐀-鿿]+")
QUOTE = re.compile(r"\"([^\"\n]+)\"|“([^”\n]+)”|«([^»\n]+)»")
STOP = frozenset("that this with have from they were what when your will would about there their then them these "
                 "sono della delle dello degli questo questa quello quella come anche però perché dove molto ancora "
                 "tutto tutti dicevi avevi detto dans avec pour mais très cette sont como pero para esto está "
                 "eres sind nicht eine einen auch noch sehr você isso esta mais".split())


# -- the words (pure) -------------------------------------------------------------------------------------------------

@lru_cache(maxsize=2048)
def stems(text: str) -> frozenset[str]:
    """The content stems of a text: a word's first STEM letters (4+ letters, no stop word), CJK in two-character
    pieces. A crude, language-agnostic stem: enough to tell that two remarks share their words. (Cached: the chat's
    earlier lines are read again at every turn.)"""
    found: set[str] = set()
    for word in TOKEN.findall(str(text or "").lower().replace("’", "'")):
        if CJK.fullmatch(word):
            found |= {word[i:i + 2] for i in range(len(word) - 1)} or {word}
        elif len(word) >= 4 and word not in STOP:
            found.add(word[:STEM])
    return frozenset(found)


def _first(key: str, text: str) -> int | None:
    """Where the first phrase of the list that no negation cancels starts (None: none)."""
    for match in cue_words.pattern(key).finditer(text):
        if not person_reading.NEGATED.search(text[:match.start()]):
            return match.start()
    return None


@lru_cache(maxsize=2048)
def forecast(sentence: str) -> bool:
    """An expectation told: a forecast or plan, or a hope (emotion_causes.wish_of +1)."""
    return _first(irony_words.FORECAST, sentence) is not None or emotion_causes.wish_of(sentence) > 0


@lru_cache(maxsize=1024)
def _outcome(text: str) -> dict:
    """person_reading.outcome_of, cached (the same sentences are read by several rules and again at the next turns)."""
    return person_reading.outcome_of(text)


@lru_cache(maxsize=2048)
def _bad_in(sentence: str) -> int | None:
    """Where one sentence's negative situation or bad outcome starts (None: none)."""
    places = [_first(irony_words.NEGATIVE, sentence), 0 if _outcome(sentence)["congruence"] < 0 else None]
    places = [place for place in places if place is not None]
    return min(places) if places else None


@lru_cache(maxsize=1024)
def _bad_at(text: str) -> int | None:
    """Where the message's first negative situation or bad outcome starts (None: none), sentence by sentence."""
    for sentence in person_reading.sentences(text):
        place = _bad_in(sentence)
        if place is not None:
            return max(0, text.find(sentence)) + place
    return None


def failed(text: str) -> bool:
    """The situation went wrong: a negative situation, a bad outcome, a hope missed in so many words."""
    return _bad_at(text) is not None or cue_words.search(emotion_causes.DESIRE_MISSED, text)


def fixed(text: str) -> str:
    """The fixed ironic phrase of pragmatics.py ("" none), read in the user's own voice as R15.10 does."""
    spoken = pragmatics.spoken_part(text)
    match = pragmatics.IRONY_PATTERN.search(spoken) or cue_words.pattern(pragmatics.IRONY_CUES).search(spoken)
    return "" if match is None else (match.group(1) if match.re is pragmatics.IRONY_PATTERN else match.group(0)).strip()


def insincere(text: str) -> bool:
    """Pragmatic insincerity (Utsumi): a positive evaluation not negated, or a fixed ironic phrase."""
    return _first(irony_words.POSITIVE, text) is not None or bool(fixed(text))


def contrast(text: str) -> tuple[int, int] | None:
    """(where the positive phrase is, where the bad situation is) when the positive words are ABOUT the bad situation:
    both in one sentence, or a short remark of its own (at most REMARK_WORDS words: "Perfetto.") beside a sentence
    telling it. A positive word of another sentence is not about it (measured on the persons' real talks)."""
    text = str(text or "")
    parts = [(text.find(sentence), sentence) for sentence in person_reading.sentences(text)]
    bad_places = []
    for start, sentence in parts:
        positive, bad = _first(irony_words.POSITIVE, sentence), _bad_in(sentence)
        if positive is not None and bad is not None:
            return start + positive, start + bad
        if bad is not None:
            bad_places.append(start + bad)
    if not bad_places:
        return None
    for start, sentence in parts:
        positive = _first(irony_words.POSITIVE, sentence)
        if positive is not None and len(sentence.split()) <= REMARK_WORDS:
            return start + positive, bad_places[0]
    return None


def depends(text: str) -> bool:
    """The answer depends on the reading: a go-ahead or a question."""
    return cue_words.search(irony_words.DEPENDS, text) or str(text or "").rstrip().endswith(("?", "？"))


# -- the rules (pure) -------------------------------------------------------------------------------------------------

def expectation(text: str, earlier: list[tuple[str, str]]) -> float:
    """R29.1 (see the module docstring). earlier: (role, text) of the chat and the day, oldest first."""
    if not failed(text) or not (fixed(text) or contrast(text)):
        return 0.0
    own = any(forecast(sentence) for sentence in emotion_causes.sentences(text)) or \
        cue_words.search(emotion_causes.DESIRE_MISSED, text)
    if own:
        return EXPECTATION_C + ALLUSION_BONUS
    here = stems(text)
    told = [sentence for role, said in earlier if role == "user" for sentence in emotion_causes.sentences(said)
            if forecast(sentence)]
    if not told:
        return 0.0
    return EXPECTATION_C + (ALLUSION_BONUS if any(stems(sentence) & here for sentence in told) else 0.0)


def sarcasm(text: str, day: list[str]) -> float:
    """R29.2 (see the module docstring). day: today's earlier messages of theirs."""
    found_at = contrast(text)
    if found_at is not None:
        found = SARCASM_C + (ORDER_BONUS if found_at[0] < found_at[1] else 0.0)
    elif _first(irony_words.POSITIVE, text) is not None and len(text.split()) <= SHORT_WORDS and \
            any(_bad_at(said) is not None for said in day):
        found = DAY_C
    else:
        return 0.0
    return found * (GOOD_DAMP if cue_words.search(person_reading.OUTCOME_GOOD, text) else 1.0)


def _around_echo(text: str) -> str:
    """The sentence of the echo (its marker or quotation) and the one after it."""
    parts = person_reading.sentences(text)
    for index, sentence in enumerate(parts):
        if _first(irony_words.ECHO, sentence) is not None or QUOTE.search(sentence):
            return " ".join(parts[index:index + 2])
    return text


def echo(text: str, earlier: list[tuple[str, str]]) -> float:
    """R29.3 (see the module docstring)."""
    marker = _first(irony_words.ECHO, text) is not None
    quoted = " ".join(part for match in QUOTE.finditer(text) for part in match.groups() if part)
    if not (marker or quoted):
        return 0.0
    content = quoted or cue_words.pattern(irony_words.ECHO).sub(" ", text)
    own = stems(content)
    if not own:
        return 0.0
    # dissociation: the situation contradicts the echoed line (in the echo's sentence or the next one), or a fixed
    # ironic phrase; positive words alone are not (warm talk is full of them: measured on the persons' real talks),
    # nor a bare quotation of a term or a title
    dissociated = failed(_around_echo(text)) or bool(fixed(text))
    if not marker and len(quoted.split()) < QUOTE_WORDS:
        return 0.0
    for _role, said in reversed(earlier):
        if len(own & stems(said)) >= min(ECHO_SHARED, len(own)):
            was_forecast = any(forecast(sentence) for sentence in emotion_causes.sentences(said))
            if dissociated or (marker and was_forecast):
                return ECHO_C + (ECHO_BONUS if was_forecast else 0.0)
            return 0.0
    return ATTRIBUTED_C if marker and quoted and forecast(quoted) else 0.0


def reading(text: str, earlier: list[tuple[str, str]] | None = None, day: list[str] | None = None,
            rules: tuple[str, ...] = RULES) -> dict[str, Any]:
    """R29.4: {"confidence", "rules": {rule: c}, "span", "ask"} of one message (confidence 0: no irony read)."""
    text, earlier, day = str(text or ""), list(earlier or []), list(day or [])
    if _outcome(text)["loss"]:
        return {"confidence": 0.0, "rules": {}, "span": "", "ask": False}
    span = fixed(text)
    found = {FIXED: FIXED_C if span else 0.0}
    positive = span or _first(irony_words.POSITIVE, text) is not None    # both rules need an insincere remark
    if EXPECTATION in rules and positive:
        found[EXPECTATION] = expectation(text, earlier)
    if SARCASM in rules and positive:
        found[SARCASM] = sarcasm(text, day)
    if ECHO in rules:
        found[ECHO] = echo(text, earlier)
    found = {name: round(value, 2) for name, value in found.items() if value > 0 and name in rules}
    confidence = round(1.0 - math.prod(1.0 - value for value in found.values()), 2) if found else 0.0
    return {"confidence": confidence, "rules": found, "span": span or " ".join(text.split()[:6]),
            "ask": ASK_LOW <= confidence < ASK_HIGH and depends(text)}


def hint(read: dict) -> str:
    """The note's words of a reading (strongest rule first)."""
    names = sorted(read["rules"], key=lambda name: (-read["rules"][name], RULES.index(name)))
    why = "; ".join(WHY[name] for name in names[:2])
    words = HIGH if read["confidence"] >= ASK_HIGH else ASK if read["ask"] else SOFT
    return words.format(why=why, c=read["confidence"])


def revise(analysis: pragmatics.Analysis, read: dict) -> pragmatics.Analysis:
    """The analysis with its fixed irony cue replaced by the reading (and the irony question only when asked)."""
    cues = [cue for cue in analysis.cues if cue.kind != pragmatics.IRONY]
    if read["confidence"] >= MIN_READING:
        cues.append(pragmatics.Cue(pragmatics.IRONY, read["span"], hint(read), read["confidence"],
                                   {"rules": dict(read["rules"])}))
    order = {kind: index for index, kind in enumerate(pragmatics.KINDS)}
    analysis.cues = sorted(cues, key=lambda cue: order.get(cue.kind, len(order)))     # stable: pragmatics' order
    analysis.questions = [item for item in analysis.questions if item != pragmatics.IRONY_QUESTION]
    if read["ask"] and read["confidence"] >= MIN_READING:
        analysis.questions.append(pragmatics.IRONY_QUESTION)
    analysis.ask = bool(analysis.questions)
    return analysis


# -- the turn (here_now.note): the settings and the context -----------------------------------------------------------

def rules_of(services: SettingsView) -> tuple[str, ...]:
    """The rules switched on (() when personality.irony_context is off: nothing here runs)."""
    personality = getattr(getattr(services, "settings", None), "personality", None)
    if not getattr(personality, SETTING, False):
        return ()
    return (FIXED,) + tuple(rule for rule, name in SETTINGS.items() if getattr(personality, name, False))


def read_context(services: ChatPresence, user_id: str | None, conversation: str | None, text: str,
                 now: Any) -> tuple[list[tuple[str, str]], list[str]]:
    """(the chat's and today's earlier (role, text), today's earlier messages of theirs); read-only, never raises."""
    earlier: list[tuple[str, str]] = []
    day: list[str] = []
    try:
        store = getattr(services, "conversations", None)
        if conversation and store is not None:
            messages = [item for item in store.list_messages(conversation)[-(HISTORY + 1):]
                        if item.get("role") in ("user", "assistant")]
            if messages and messages[-1].get("role") == "user" and str(messages[-1].get("content") or "").strip() == text.strip():
                messages = messages[:-1]                   # the message itself, already recorded
            earlier = [(str(item["role"]), str(item.get("content") or "")) for item in messages[-HISTORY:]]
        presence = getattr(getattr(services, "settings", None), "presence", None)
        if getattr(presence, "diary", False):
            from engine.domains.everyday.presence.diary import diary_store

            entries = [entry for entry in diary_store(services).entries(user_id, now.date())
                       if entry.get("conversation_id") != conversation][-DAY_ENTRIES:]
            day = [str(entry.get("user") or "") for entry in entries]
            earlier = [pair for entry in entries for pair in (("user", str(entry.get("user") or "")),
                                                               ("assistant", str(entry.get("assistant") or "")))] + earlier
    except Exception as exc:                               # a help: the message alone is still read
        logger.info("Irony context not read: %s", exc)
    return earlier, day


def revised(services: ChatPresence, analysis: pragmatics.Analysis, user_id: str | None, conversation: str | None,
            text: str, now: Any) -> pragmatics.Analysis:
    """here_now's hook: the analysis as it was when off, else with the one irony reading."""
    rules = rules_of(services)
    if not rules:
        return analysis
    earlier, day = read_context(services, user_id, conversation, text, now) if len(rules) > 1 else ([], [])
    return revise(analysis, reading(text, earlier, day, rules))


__all__ = ["RULES", "SETTING", "SETTINGS", "stems", "forecast", "failed", "insincere", "contrast", "depends", "expectation",
           "sarcasm", "echo", "reading", "hint", "revise", "rules_of", "read_context", "revised"]
