"""
The rules of shared_memory.py (R8.2, GR2) on the words of the OWNER's message in a personal turn: what may become a
SHARED LABEL (a name the two gave to something, a running joke, a moment both remember, something the self already
knows of them), which confirmed labels the owner just used, and a laugh. Rules only, no model; nothing here is kept:
a candidate goes to the owner as a PROPOSAL (engine/memory/shared_labels.py) and enters the self's state only once
the owner confirms it; a quoted phrase is remembered only as a short hash (to notice its second use).

SCIENCE (docs/PERSONALITY_GAP_REVIEW_2026-10-13.md 3.2)
  Conceptual pacts (Brennan & Clark 1996): partners converge on names for things and keep them with that partner.
  Shared humour, not one partner being funny, tracks relationship satisfaction (Hall 2017, meta-analysis).
  ESTABLISHED (correlational for humour).

WHAT IS OURS
  - NAME: "let's call it X" / "chiamiamolo X" (and FR, ES, DE); a phrase in quotes the owner uses in a SECOND
    personal turn (its hash was seen before). JOKE: a phrase in quotes with a laugh in the same message. MOMENT:
    "remember when X" / "ti ricordi quando X". KNOWN ("what you already know of me"): "you already know (that) X" /
    "sai già che X" / "as you know, X".
  - A label is at most LABEL_MAX (40) characters, cut at a word; under 2 characters it is nothing.
  - SAFEGUARDS (the review's cost / risk): never a label touching health, illness or death, and never one that may
    name another person (a capitalised word after the first, except "I"): those are not proposed at all.
"""

from __future__ import annotations

import hashlib
import re

LABEL_MAX = 40
MIN_CHARS = 2
QUOTED_KEEP = 64                        # hashes of quoted phrases remembered (never the words)
KINDS = ("name", "joke", "moment", "known")
_TAIL = r"(?P<label>[^.;:!?\n]{2,80})"
NAME = re.compile(r"(?:\blet'?s call (?:it|this|that)|\blet us call (?:it|this|that)|\bchiamiamol[oa]|"
                  r"\blo chiameremo|\bla chiameremo|\bappelons-le|\bappelons-la|\bllamémosl[oa]|\bllamemosl[oa]|"
                  r"\bnennen wir (?:es|das))\s*,?\s+" + _TAIL, re.IGNORECASE)
MOMENT = re.compile(r"(?:\b(?:do you )?remember when|\bti ricordi quando|\bricordi quando|\btu te souviens quand|"
                    r"\bte acuerdas (?:de )?cuando|\bweißt du noch,? als)\s+" + _TAIL, re.IGNORECASE)
KNOWN = re.compile(r"(?:\byou already know(?: that)?|\bas you know,?|\bsai già(?: che)?|\bcome sai,?|"
                   r"\btu sais déjà(?: que)?|\bya sabes(?: que)?|\bdu weißt (?:ja|schon),?(?: dass)?)\s+" + _TAIL,
                   re.IGNORECASE)
QUOTED = re.compile(r"[\"“«„]([^\"“”«»„\n]{2,60})[\"”»“]")
# "aha" (an insight) is no laugh: two syllables at least, "haha", "ahah" (review 2026-10-29)
LAUGH = re.compile(r"(?:\b(?:a?(?:ha){2,}h?|ah(?:ah)+a?|(?:he){2,}|lol|lmao|rotfl|xd|che ridere|mdr|jajaja\w*)\b"
                   r"|😂|🤣|😆|😹)", re.IGNORECASE)
SENSITIVE = re.compile(r"\b(?:health|ill|illness|sick|disease|doctor|hospital|therap\w*|cancer|death|dead|died|"
                       r"funeral|depress\w*|salute|malat\w*|medic\w*|ospedal\w*|terapi\w*|cancro|tumore|morte|mort[oa]|"
                       r"funeral\w*|lutto|maladie|médecin|hôpital|enfermedad|médico|hospital|krank\w*|arzt|tod)\b",
                       re.IGNORECASE)
PRONOUNS = ("I", "I'm", "I've", "I'd", "I'll")


def label(text: str) -> str:
    """The label of some words: quotes and spaces cleaned, at most LABEL_MAX characters cut at a word ("" = none)."""
    words = " ".join(str(text or "").replace("’", "'").strip(" \"'“”«»„,.;:!?").split())
    if len(words) > LABEL_MAX:
        words = words[:LABEL_MAX + 1].rsplit(" ", 1)[0] if " " in words[:LABEL_MAX + 1] else words[:LABEL_MAX]
    words = words.strip(" ,;:")
    return words if len(words) >= MIN_CHARS else ""


def allowed(text: str) -> bool:
    """Not a label: empty, touching health or death, or possibly naming another person (see the module docstring)."""
    if not text or len(text) > LABEL_MAX or SENSITIVE.search(text):
        return False
    words = text.split()
    return not any(word[:1].isupper() and word not in PRONOUNS for word in words[1:])


def digest(text: str) -> str:
    return hashlib.blake2s(" ".join(str(text or "").lower().split()).encode("utf-8"), digest_size=6).hexdigest()


def read(text: str, seen=()) -> dict:
    """
    The owner's message by the rules: {"candidates": [{"label", "kind"}], "quoted": [hashes of its quoted phrases],
    "laugh": bool}. `seen` = the hashes of the quoted phrases of earlier personal turns.
    """
    text = str(text or "")
    laugh = bool(LAUGH.search(text))
    found: list[dict] = []
    for pattern, kind in ((NAME, "name"), (MOMENT, "moment"), (KNOWN, "known")):
        for match in pattern.finditer(text):
            if kind == "known" and text[match.end():match.end() + 1] in ("?", "？"):
                continue           # "come sai che...?" asks how she knows: nothing known (review 2026-10-29)
            found.append({"label": label(match.group("label")), "kind": kind})
    quoted = []
    for match in QUOTED.finditer(text):
        words = label(match.group(1))
        if not words:
            continue
        key = digest(words)
        quoted.append(key)
        if laugh:
            found.append({"label": words, "kind": "joke"})
        elif key in set(seen):
            found.append({"label": words, "kind": "name"})
    unique: dict[str, dict] = {}
    for item in found:
        if allowed(item["label"]) and digest(item["label"]) not in unique:
            unique[digest(item["label"])] = item
    return {"candidates": list(unique.values()), "quoted": sorted(set(quoted)), "laugh": laugh}


def mentioned(text: str, labels: dict) -> list[str]:
    """The ids of the confirmed labels (id -> label) whose words the owner used in this message."""
    folded = " ".join(str(text or "").lower().split())
    # whole words: the label "ok" is not in "booked" (review 2026-10-29)
    return sorted(key for key, words in labels.items() if words and re.search(
        r"(?<!\w)" + re.escape(" ".join(str(words).lower().split())) + r"(?!\w)", folded))
