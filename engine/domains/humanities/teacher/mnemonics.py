"""
Memory techniques that can be CHECKED by code: the major system (numbers <-> consonant sounds), chunking, peg lists,
acrostics, memory palaces (loci in order, recall tests).

Major system, Italian convention ("sistema fonetico"): 0 s z · 1 t d · 2 n gn · 3 m · 4 r · 5 l gl(i) · 6 c / g / sc soft
(ce ci ge gi sce sci) · 7 c / g hard, k, q · 8 f v · 9 p b. Vowels, h, w, y and j add nothing; a double consonant is
one sound ("matto" = 31); x = c + s (70). English uses sounds, not spelling: the rules here are a spelling-based
approximation (ph = 8, th = 1, sh / ch / soft g = 6, soft c = 0), so silent letters ("knife") need a human check.
"""

from __future__ import annotations

import re
import unicodedata

MAJOR_SOUNDS = {
    "it": {"0": "s, z", "1": "t, d", "2": "n, gn", "3": "m", "4": "r", "5": "l, gl(i)",
           "6": "c / g / sc soft (ce, ci, ge, gi, sce, sci)", "7": "c / g hard, k, q (ca, co, chi, ga, ghi)",
           "8": "f, v", "9": "p, b"},
    "en": {"0": "s, z, soft c", "1": "t, d, th", "2": "n", "3": "m", "4": "r", "5": "l",
           "6": "j, sh, ch, soft g", "7": "k, hard c, hard g, q, ck", "8": "f, v, ph", "9": "p, b"},
}
SIMPLE = {"s": "0", "z": "0", "t": "1", "d": "1", "n": "2", "m": "3", "r": "4", "l": "5", "f": "8", "v": "8",
          "p": "9", "b": "9", "k": "7", "q": "7"}
SOFT_VOWELS = "eiy"

PEGS = {
    "en_rhyme": ("hero", "bun", "shoe", "tree", "door", "hive", "sticks", "heaven", "gate", "wine", "hen"),
    "en_shape": ("egg", "candle", "swan", "handcuffs", "sailboat", "hook", "golf club", "boomerang", "snowman",
                 "balloon on a string", "bat and ball"),
    "it_forma": ("uovo", "candela", "cigno", "manette", "barca a vela", "uncino", "mazza da golf", "boomerang",
                 "pupazzo di neve", "palloncino", "mazza e palla"),
}


def _plain(word: str) -> str:
    return unicodedata.normalize("NFKD", word).encode("ascii", "ignore").decode().lower()


def word_digits(word: str, language: str = "it") -> str:
    """The major-system number a word encodes."""
    text = re.sub(r"[^a-z]", "", _plain(word))
    language = "en" if str(language).lower().startswith("en") else "it"
    digits: list[str] = []
    i = 0
    last = ""

    def add(digit: str, sound: str):
        nonlocal last
        if sound != last:                               # a double consonant is one sound
            digits.append(digit)
        last = sound

    while i < len(text):
        c = text[i]
        nxt = text[i + 1] if i + 1 < len(text) else ""
        nxt2 = text[i + 2] if i + 2 < len(text) else ""
        if c in "aeiouwyh" or (c == "j" and language == "it"):
            last = "" if c in "aeiou" else last
            i += 1
            continue
        if language == "it":
            if c == "g" and nxt == "n":
                add("2", "gn"); i += 2; continue
            if c == "g" and nxt == "l" and nxt2 == "i":
                add("5", "gl"); i += 2; continue
            if c == "s" and nxt == "c" and nxt2 in "ei" and nxt2:
                add("6", "sc"); i += 2; continue
            if c in "cg":
                if nxt == c:                             # "cc", "gg": the sound of the second decides
                    i += 1
                    continue
                if nxt == "h":
                    add("7", c + "h"); i += 2; continue
                if nxt and nxt in "ei":
                    add("6", c + "soft")
                    i += 2 if nxt == "i" and nxt2 in "aou" and nxt2 else 1   # "cia", "gio": the i is silent
                    continue
                add("7", c + "hard"); i += 1; continue
            if c == "x":
                add("7", "k"); add("0", "s"); i += 1; continue
        else:
            pair = c + nxt
            if pair == "ph":
                add("8", "f"); i += 2; continue
            if pair == "th":
                add("1", "th"); i += 2; continue
            if pair in ("sh", "ch"):
                add("6", "sh"); i += 2; continue
            if c == "j":
                add("6", "j"); i += 1; continue
            if pair == "ck":
                add("7", "k"); i += 2; continue
            if pair == "gh":
                i += 2; continue                         # mostly silent (night, though)
            if c == "c":
                if nxt == "c":
                    i += 1
                    continue
                add("0" if nxt and nxt in SOFT_VOWELS else "7", "s" if nxt and nxt in SOFT_VOWELS else "k")
                i += 1
                continue
            if c == "g":
                if nxt == "g":
                    i += 1
                    continue
                add("6" if nxt and nxt in SOFT_VOWELS else "7", "j" if nxt and nxt in SOFT_VOWELS else "g")
                i += 1
                continue
            if c == "x":
                add("7", "k"); add("0", "s"); i += 1; continue
        if c in SIMPLE:
            sound = {"z": "s", "d": "t", "v": "f", "b": "p", "q": "k"}.get(c, c)
            add(SIMPLE[c], sound if language == "en" else c)
        i += 1
    return "".join(digits)


def check_words(number: str, words: list[str], language: str = "it") -> dict:
    """Do these words encode this number, in order?"""
    target = re.sub(r"\D", "", str(number))
    if not target:
        raise ValueError("give a number")
    parts = [{"word": w, "digits": word_digits(w, language)} for w in words]
    got = "".join(p["digits"] for p in parts)
    position = next((i for i, (a, b) in enumerate(zip(got, target)) if a != b), None)
    if position is None and len(got) != len(target):
        position = min(len(got), len(target))
    return {"number": target, "encoded": got, "matches": got == target, "words": parts,
            "first_mismatch_at": position,
            "note": "" if language.startswith("it") else "English: spelling-based approximation; check silent letters"}


def encode_hint(number: str, language: str = "it", chunk: int = 2) -> dict:
    digits = re.sub(r"\D", "", str(number))
    if not digits:
        raise ValueError("give a number")
    table = MAJOR_SOUNDS["en" if str(language).startswith("en") else "it"]
    groups = chunks(digits, chunk)
    return {"number": digits, "chunks": groups,
            "sounds": [[{"digit": d, "sounds": table[d]} for d in group] for group in groups],
            "how": "find a vivid word (vowels free) for each chunk, then link the images in a story; "
                   "check the words with action major_check"}


def chunks(text: str, size: int = 3) -> list[str]:
    size = max(1, int(size))
    clean = re.sub(r"\s+", "", str(text))
    return [clean[i:i + size] for i in range(0, len(clean), size)]


def acrostic_check(items: list[str], sentence: str) -> dict:
    words = re.findall(r"[^\W\d_]+", sentence)
    wanted = [_plain(i)[:1] for i in items]
    got = [_plain(w)[:1] for w in words]
    return {"items_initials": "".join(wanted).upper(), "sentence_initials": "".join(got).upper(),
            "matches": wanted == got, "words": len(words), "items": len(items)}


def palace_test(palace: dict, answers: list[str]) -> dict:
    placed = [spot for spot in palace.get("placements", []) if spot.get("item")]
    if not placed:
        raise ValueError("nothing is placed in this palace yet")
    rows, right = [], 0
    for n, spot in enumerate(placed):
        given = answers[n] if n < len(answers) else ""
        ok = _plain(given).strip() == _plain(spot["item"]).strip() or (
            len(_plain(spot["item"])) > 4 and _plain(spot["item"]).strip() in _plain(given))
        right += ok
        rows.append({"locus": spot["locus"], "given": given, "item": spot["item"], "right": ok})
    return {"right": right, "total": len(placed), "percent": round(100 * right / len(placed), 1), "rows": rows}
