"""
R26.3: what a friend tells of how SOMEONE ELSE treated her, as a friend really tells it (the owner, 2026-11-13): "è
stata sgarbata con me", "mi ha trattata male", "mi ha chiamata stupida", "mi sono sentita ferita da come mi ha
parlato", and the kind acts alike, "è stato carino con me", "mi ha fatto un regalo". impression_told.split reads only a
copula and a trait word; this reads the ACT told. Pure rules, no I/O, no model, no text kept.

    read(sentence, before) -> [{"who", "key", "role", "cues", "w"}]

  cues   the labels of the act (impression_words.TRAITS, AXES), each in -1..1
  w      how much the act would tell had she lived it (Jones & Davis 1965, as impression_words.ACTS): impressions.py
         gives a told act HALF of it (second-hand weighs below first-hand: Hovland & Weiss 1951)
The good and the bad pass the same way (the owner, 2026-11-13): every unkind act has a kind mirror with the same
weight and the same strength, no negativity or positivity bias in what is told. A negated act ("non mi ha mai
trattata male") tells nothing (the absence of an act is no act). The person is the sentence's own referent; without
one, the only person named earlier in the same message (`before`), never a vocative; never across messages.
"""

from __future__ import annotations

import re

from engine.assistant.language import impression_names, impression_told

UNKIND, KIND = {"rude": 1.0, "warmth": -0.8}, {"kind": 1.0, "warmth": 0.8}
HARSH, WARM = {"rude": 1.0, "warmth": -1.0}, {"kind": 1.0, "warmth": 1.0}
NEGLECT, CARE = {"caring": -1.0, "warmth": -0.6}, {"caring": 1.0, "warmth": 0.6}
_ME = r"(?:mi|m'|me)\s*"
_HAS = r"(?:ha|hanno|has|had|a|hat)\s+"
# (pattern after the referent, cues, weight): mirrored pairs, the same weight on each side
ACTS = (
    (rf"(?:è|e'|era)\s+stat[oa]\s+(?:(?:molto|proprio|davvero|così|un po')\s+)*(?:sgarbat[oa]|scortese|maleducat[oa]|"
     r"antipatic[oa]|brusc[oa]|cattiv[oa]|aggressiv[oa]|offensiv[oa])\s+(?:con me|nei miei confronti)|"
     r"(?:was|has been)\s+(?:(?:so|really|very)\s+)*(?:rude|mean|nasty|unkind|harsh)\s+(?:to|with)\s+me|"
     rf"{_ME}{_HAS}trattat[oa]\s+male|treated me (?:badly|poorly)|{_ME}{_HAS}maltrat(?:é|ado|ada|tato|tata)",
     UNKIND, 0.75),
    (rf"(?:è|e'|era)\s+stat[oa]\s+(?:(?:molto|proprio|davvero|così|un po')\s+)*(?:carin[oa]|gentile|dolce|premuros[oa]|"
     r"affettuos[oa]|generos[oa]|simpatic[oa])\s+(?:con me|nei miei confronti)|"
     r"(?:was|has been)\s+(?:(?:so|really|very)\s+)*(?:nice|kind|sweet|lovely|gentle)\s+(?:to|with)\s+me|"
     rf"{_ME}{_HAS}trattat[oa]\s+(?:bene|con (?:gentilezza|dolcezza|rispetto))|treated me (?:well|kindly)",
     KIND, 0.75),
    (rf"{_ME}{_HAS}(?:chiamat[oa]|dat[oa] dell[ao'])\s*(?:stupid[oa]|idiota|cretin[oa]|scem[oa]|inutile|incapace)|"
     rf"{_ME}{_HAS}(?:insultat[oa]|offes[oa]|umiliat[oa]|deris[oa]|urlato contro|sgridat[oa]|aggredit[oa])|"
     r"called me (?:stupid|an idiot|useless|dumb)|insulted me|humiliated me|yelled at me|shouted at me|"
     rf"{_ME}{_HAS}(?:insult(?:ado|ada|ée?)|humill(?:ado|ada)|beleidigt|angeschrien)", HARSH, 1.0),
    (rf"{_ME}{_HAS}(?:fatto|dato)\s+(?:un regalo|un complimento|i complimenti|una sorpresa|un abbraccio)|"
     rf"{_ME}{_HAS}(?:regalato|lodat[oa]|abbracciat[oa]|consolat[oa]|elogiat[oa])|"
     r"gave me (?:a present|a gift|a hug)|complimented me|praised me|hugged me|comforted me|"
     rf"{_ME}{_HAS}(?:regal(?:ado|é)|fait un cadeau|beschenkt|gelobt)", WARM, 1.0),
    (rf"{_ME}{_HAS}(?:ignorat[oa]|trascurat[oa]|lasciat[oa] sola?)|ignored me|neglected me|left me alone",
     NEGLECT, 0.7),
    (rf"{_ME}{_HAS}(?:aiutat[oa]|ascoltat[oa]|sostenut[oa])|helped me|listened to me|supported me", CARE, 0.7),
)
_ADVERBS = r"(?:(?:oggi|ieri|stamattina|stasera|di nuovo|ancora|anche|today|yesterday|again|also|even|really|ha)\s+)*"
_REF = re.compile(impression_told._REFERENT.replace(impression_told.OWNER_OF, impression_names.ROLES))
_FIRST = [(re.compile(rf"(?:^|[\s,;:]){_ADVERBS}(?P<neg>non\s+|never\s+|didn't\s+|did not\s+)?(?:{words})", re.IGNORECASE),
           cues, weight) for words, cues, weight in ACTS]
# "mi sono sentita ferita da come mi ha parlato X" / "I felt hurt by the way X spoke to me": the felt act, mirrored
FELT = (
    (r"(?:mi sono sentit[oa]|I felt|me sent[íi]|je me suis senti(?:e)?)\s+(?:(?:molto|così|so|very)\s+)?(?:ferit[oa]|"
     r"offes[oa]|umiliat[oa]|sminuit[oa]|hurt|offended|humiliated|belittled|herid[oa]|bless[ée]e?)", UNKIND, 0.75),
    (r"(?:mi sono sentit[oa]|I felt|me sent[íi]|je me suis senti(?:e)?)\s+(?:(?:molto|così|so|very)\s+)?(?:apprezzat[oa]|"
     r"capit[oa]|accolt[oa]|valorizzat[oa]|coccolat[oa]|appreciated|understood|valued|cared for|apreciad[oa])",
     KIND, 0.75),
)
_FELT = [(re.compile(rf"(?<!non )(?:{words})\s+(?:da|by|per|when|quando|from|par|por)\b", re.IGNORECASE), cues, weight)
         for words, cues, weight in FELT]
FUNCTION = {"Quando", "Perché", "Poi", "Allora", "Ma", "Però", "Dopo", "Prima", "Mentre", "Se", "Anche", "Ecco", "Pure",
            "When", "Then", "But", "After", "Before", "While", "If", "Because", "Also", "And", "So", "Cuando", "Pero",
            "Quand", "Mais", "Als", "Aber", "Dann"}
_VOCATIVE = re.compile(r"^\s*(?:[^\W\d_]+\s+)?[A-Z][a-zà-ÿ]+\s*,")      # "Anna, ...", "Buonanotte Anna, ..."


def _who(match: re.Match) -> tuple[str, str, str] | None:
    if match.group("owner"):
        return "the person they work for", "owner_of", "owner_of"
    if match.group("role"):
        role = re.sub(r"^(?:il|la|lo)\s+", "", match.group("role").lower()).split()[-1]
        return f"their {role}", f"role:{role}", role
    words = match.group("name").split()
    words = words[1:] if words[0] in FUNCTION else words          # "Quando Alex": the sentence's first word
    if not words or words[0] in impression_told.NOT_NAMES:
        return None
    name = " ".join(words)
    return name, f"name:{name.lower()}", "name"


def referents(sentence: str) -> list[tuple[str, str, str]]:
    """The people a sentence names (a vocative "Anna, ..." is the listener, never one of them)."""
    return [who for _, who in _named(sentence)]


def _named(sentence: str) -> list[tuple[int, tuple[str, str, str]]]:
    text = _VOCATIVE.sub(lambda match: " " * len(match.group()), sentence)      # the same offsets
    return [(match.start(), who) for match in _REF.finditer(text) for who in [_who(match)] if who]


def _doer(sentence: str, at: int, felt: bool) -> tuple[str, str, str] | None:
    """Who did it: the person named nearest before the act (the subject), else the first after; after it for a
    felt act ("ferita da come mi ha parlato X")."""
    named = _named(sentence)
    before = [who for start, who in named if start < at]
    after = [who for start, who in named if start >= at]
    if felt:
        return (after or before or [None])[0]
    return before[-1] if before else (after[0] if after else None)


def read(sentence: str, before: list[tuple[str, str, str]]) -> list[dict]:
    """The acts this sentence tells of someone else (see the module docstring)."""
    sentence, who, cues, weight = str(sentence or ""), None, {}, 0.0
    for pattern, labels, w in _FIRST + _FELT:
        found = pattern.search(sentence)
        if not found:
            continue
        if "neg" in pattern.groupindex and found.group("neg"):
            return []                                   # a negated act tells nothing, either way
        if who is None:
            people = {person[1] for person in before}
            who = _doer(sentence, found.start(), "neg" not in pattern.groupindex) or \
                (before[0] if len(people) == 1 else None)
            if who is None:
                return []                               # no one to give it to: a wrong person is worse than none
        for label, value in labels.items():             # several acts in one sentence: summed, the good and the bad alike
            cues[label] = round(max(-1.0, min(1.0, cues.get(label, 0.0) + value)), 3)
        weight = max(weight, w)
    return [{"who": who[0], "key": who[1], "role": who[2], "cues": cues, "w": weight}] if who else []


__all__ = ["ACTS", "FELT", "read", "referents"]
