"""
Requirement sentences -> property specs (LAB-3). Pure text work on the tables of cues.py: no model, no file, no run.

  has_cue(text)          the zero-cost path: one compiled regex over the text; False = nothing to check (a normal
                         turn pays this search only, a few microseconds)
  requirements(texts)    [(source, text)] -> [Requirement]: one per (sentence, kind), with its parameters (bounds,
                         keys, sort order and key, input class, exception, time bound and size) and the names the
                         sentence gives explicitly (`name`, name()); duplicates across sources dropped

A sentence counts when a kind's cue is in it, it is not a question, it is not about the suite or the build, a positive
cue is not negated just before ("not sorted", "non in UTC"), and (for the kinds that need it) it holds a requirement
word (must, always, every, returns, deve, sempre, ogni, restituisce...). A kind whose parameters cannot be read (a
"raises" without the inputs it speaks of) is left out: nothing is made up.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from engine.coding.verification.properties import cues

MAX_SENTENCE_CHARS = 400
MAX_REQUIREMENTS = 12
REQUEST = "request"


@dataclass(frozen=True)
class Requirement:
    kind: str
    sentence: str
    params: tuple = ()                     # sorted (name, value) pairs: hashable
    names: tuple = ()                      # functions the sentence names explicitly (`name`, name())
    words: tuple = ()                      # identifier-like words of the sentence (bare function names)
    source: str = REQUEST                  # "request" or "spec:<path>" (a spec / an issue the turn read)

    @property
    def options(self) -> dict:
        return dict(self.params)

    def key(self) -> tuple:
        return (self.kind, " ".join(self.sentence.lower().split()), self.params)


def has_cue(text: str) -> bool:
    """A stem of some kind is in the text (lower-cased substring tests only: microseconds)."""
    if not text:
        return False
    lowered = text.lower()
    return any(stem in lowered for stem in cues.ALL_STEMS)


def sentences(text: str) -> list[str]:
    from engine.agents.modes.requirements import unwrapped       # a wrapped line is not the end of a sentence
    parts = [part.strip(" \t-*•>#") for part in cues.SENTENCE_SPLIT.split("\n".join(unwrapped(text or "")))]
    return [part[:MAX_SENTENCE_CHARS] for part in parts if part and len(part) >= 6]


def _number(raw: str) -> float:
    value = float(raw.replace(",", "."))
    return int(value) if value.is_integer() else value


def _negated(sentence: str, start: int) -> bool:
    return cues.NEGATION_BEFORE.search(sentence[:start]) is not None


def _range_params(sentence: str) -> dict | None:
    params: dict = {}

    def target_after(match: re.Match) -> str:
        return "length" if cues.COUNT_NOUN.match(sentence[match.end():]) else "value"

    found = cues.BETWEEN.search(sentence)
    if found:
        low, high = sorted((_number(found.group(1)), _number(found.group(2))))
        return {"low": low, "high": high, "target": target_after(found)}
    for pattern, side in ((cues.AT_MOST, "high"), (cues.AT_LEAST, "low")):
        found = pattern.search(sentence)
        if found:
            raw = next(group for group in found.groups() if group is not None)
            params[side] = _number(raw)
            params["target"] = target_after(found)
    if params:
        return params
    if cues.NON_NEGATIVE.search(sentence):
        return {"low": 0, "target": "value"}
    if cues.POSITIVE.search(sentence):
        return {"low": 0, "low_strict": True, "target": "value"}
    if cues.PERCENTAGE.search(sentence) and not cues.PERCENT_CHANGE.search(sentence):
        return {"low": 0, "high": 100, "target": "value"}
    if cues.PROBABILITY.search(sentence):
        return {"low": 0, "high": 1, "target": "value"}
    return None


def _sort_params(sentence: str) -> dict:
    params: dict = {"descending": bool(cues.SORT_DESCENDING.search(sentence))}
    found = cues.SORT_KEY.search(sentence)
    if found:
        key = found.group(1) or found.group(2)
        if key and key.lower() not in ("ascending", "descending", "crescente", "decrescente", "the", "a"):
            params["key"] = key
    return params


def _input_class(sentence: str) -> tuple[str, str]:
    """(input class, invalid family) the sentence speaks of; ("any", "") when it names none."""
    for name, pattern in cues.INPUT_CLASSES:
        if pattern.search(sentence):
            family = next((fam for fam, cue in cues.INVALID_FAMILIES if cue.search(sentence)), "")
            return name, family
    return "any", ""


def _perf_params(match: re.Match, sentence: str) -> dict | None:
    amount, unit = _number(match.group(1)), match.group(2).lower()
    factor = next((scale for prefix, scale in cues.UNIT_SECONDS if unit.startswith(prefix)), None)
    if factor is None or amount <= 0:
        return None
    params: dict = {"seconds": round(amount * factor, 6)}
    size = cues.PERF_SIZE.search(sentence)
    if size:
        digits = re.sub(r"[,._' ]", "", size.group(1))
        if digits.isdigit():
            params["size"] = min(int(digits) * cues.SIZE_MULTIPLIERS.get((size.group(2) or "").lower(), 1), 2_000_000)
    return params


def _format_params(sentence: str) -> dict | None:
    if cues.FORMAT_IGNORED.search(sentence):
        return None
    for name, cue in cues.FORMAT_CUES.items():
        found = cue.search(sentence)
        if found and not _negated(sentence, found.start()):
            return {"name": name, "check": cues.FORMATS[name]}
    return None


def params_of(kind: str, sentence: str, match: re.Match) -> dict | None:
    """The parameters of one kind in one sentence; None = the kind cannot be checked from what the sentence says."""
    if kind == cues.RANGE:
        return _range_params(sentence)
    if kind == cues.SORTED:
        return _sort_params(sentence)
    if kind == cues.JSON:
        found = cues.JSON_KEYS.search(sentence)
        keys = [name for name in cues.JSON_KEY_NAME.findall(found.group(1)) if name.lower() not in
                ("and", "e", "et", "y", "und")] if found else []
        return {"keys": keys} if keys else {}
    if kind == cues.NO_EXCEPTION:
        input_class, family = _input_class(sentence)
        return {"input_class": input_class, "family": family}
    if kind == cues.RAISES:
        input_class, family = _input_class(sentence)
        if input_class == "any":
            return None                                     # "raises ValueError" for which inputs? not said
        return {"exception": match.group(1), "input_class": input_class, "family": family}
    if kind == cues.PERFORMANCE:
        return _perf_params(match, sentence)
    if kind == cues.RETURNS_TYPE:
        wanted = cues.RETURN_TYPES.get(match.group(1).lower())
        return {"type": wanted} if wanted else None
    if kind == cues.FORMAT:
        return _format_params(sentence)
    if kind == cues.ROUNDTRIP:
        nested = re.search(r"(\w+)\(\s*(\w+)\(\s*(\w+)\s*\)\s*\)\s*==\s*\3\b", sentence)
        return {"outer": nested.group(1), "inner": nested.group(2)} if nested else {}
    return {}


# Kinds whose cue is itself a negation ("never raises", "no duplicates"): no negation check before it
SELF_NEGATIVE = {cues.NO_EXCEPTION, cues.UNIQUE, cues.PURE, cues.NOT_NONE, cues.NON_EMPTY}


def in_sentence(sentence: str, source: str = REQUEST) -> list[Requirement]:
    if cues.QUESTION.search(sentence) or cues.OTHER_SUBJECT.search(sentence):
        return []
    found: list[Requirement] = []
    has_requirement_word: bool | None = None
    lowered = sentence.lower()
    for kind, (cue, needs_word) in cues.KINDS.items():
        if not any(stem in lowered for stem in cues.KIND_STEMS[kind]):
            continue
        match = cue.search(sentence)
        if match is None:
            continue
        if kind not in SELF_NEGATIVE and _negated(sentence, match.start()):
            continue
        if needs_word:
            if has_requirement_word is None:
                has_requirement_word = cues.REQUIREMENT_WORDS.search(sentence) is not None
            if not has_requirement_word:
                continue
        params = params_of(kind, sentence, match)
        if params is None:
            continue
        names = tuple(dict.fromkeys(a or b for a, b in cues.CALLED_NAME.findall(sentence)))
        names = tuple(name.rsplit(".", 1)[-1] for name in names)
        words = tuple(dict.fromkeys(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", sentence)))
        found.append(Requirement(kind, sentence, tuple(sorted((k, _freeze(v)) for k, v in params.items())),
                                 names, words, source))
    if any(r.kind == cues.UTC for r in found):
        found = [r for r in found if r.kind != cues.AWARE]   # UTC implies aware: one check
    return found


def requirements(texts: list[tuple[str, str]]) -> list[Requirement]:
    """The checkable requirements of the texts (source, text), in order, at most MAX_REQUIREMENTS."""
    seen: set = set()
    result: list[Requirement] = []
    for source, text in texts:
        if not has_cue(text):
            continue
        for sentence in sentences(text):
            if not has_cue(sentence):
                continue
            for requirement in in_sentence(sentence, source):
                key = requirement.key()
                if key in seen:
                    continue
                seen.add(key)
                result.append(requirement)
                if len(result) >= MAX_REQUIREMENTS:
                    return result
    return result


def _freeze(value):
    return tuple(value) if isinstance(value, list) else value


__all__ = ["Requirement", "has_cue", "in_sentence", "params_of", "requirements", "sentences"]
