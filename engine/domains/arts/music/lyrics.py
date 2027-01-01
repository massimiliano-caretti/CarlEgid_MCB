"""
Lyrics computed: syllables and metre, rhymes, singable-translation checks, synced lyrics (.lrc).

Italian METRIC syllables of a line (the count of Italian prosody):
  - syllables of each word: one per vowel nucleus; i / u next to another vowel form a diphthong (pie-de, buo-no)
    unless accented (pa-ù-ra); two strong vowels (a e o) are a hiatus (po-e-ta); the i of ci / gi / sci before a
    vowel and the u of qu / gu before a vowel are not vowels (cia-o, ac-qua); a short word ending in a stressed
    i / u + vowel is split (vi-a, mi-a, tu-a, du-e), as in the poets' usual count;
  - synalepha: a word ending in a vowel and the next starting with a vowel (or h + vowel) join (selva oscura = 4);
  - the last word decides: ending in an accented vowel or a one-syllable word = tronca (+1), otherwise piana (+0);
    sdrucciole (stress on the third-last syllable) cannot be told without a dictionary: mark the accent (e.g.
    "lùcido") and it is counted (-1).
  Names: quinario 5, senario 6, settenario 7, ottonario 8, novenario 9, decasillabo 10, endecasillabo 11.
English syllables: the hyphenation dictionary (pyphen) when installed, else the vowel-group rule of
engine/domains/arts/writing/readability.py; English stress is not computed.
Rhymes: Italian from the stressed vowel of the last word to its end (rima perfetta); English from the last vowel
group (silent final e skipped, y read as i). Stanzas are separated by blank lines; each gets its own scheme (ABAB...).
LRC: "[mm:ss.xx]text" lines (several time tags per line allowed), the tags ti / ar / al / by / offset (milliseconds,
applied when reading) / length.
"""

from __future__ import annotations

import re
import unicodedata

from engine.domains.arts.music import MusicError

VOWELS = set("aeiouàèéìíòóùú")
STRONG = set("aeoàèéòóìíùú")                    # accented i / u behave as strong (they break a diphthong)
ACCENTED = set("àèéìíòóùú")
METRES = {3: "ternario", 4: "quaternario", 5: "quinario", 6: "senario", 7: "settenario", 8: "ottonario",
          9: "novenario", 10: "decasillabo", 11: "endecasillabo", 12: "dodecasillabo", 14: "doppio settenario"}
SHORT_HIATUS = re.compile(r"^[^aeiouàèéìíòóùú]*[iu][ae]$")
WORD = re.compile(r"[a-zàèéìíòóùúäëïöüçñ']+", re.IGNORECASE)
LRC_TIME = re.compile(r"\[(\d{1,3}):(\d{1,2}(?:[.:]\d{1,3})?)\]")
LRC_TAG = re.compile(r"^\[(ti|ar|al|au|by|offset|length|re|ve):([^\]]*)\]\s*$", re.IGNORECASE)


# --------------------------------------------------------------------------- #
# Italian
# --------------------------------------------------------------------------- #

def _plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))


def _nuclei(word: str) -> list[tuple[int, int]]:
    """(start, end) of each vowel nucleus of an Italian word, diphthongs kept together."""
    word = word.lower().replace("'", "").replace("’", "")
    letters = list(word)
    vowel = [c in VOWELS for c in letters]
    for i, c in enumerate(letters):                     # consonantal u (qu, gu + vowel), diacritic i (ci, gi, sci)
        nxt = letters[i + 1] if i + 1 < len(letters) else ""
        prev = letters[i - 1] if i else ""
        if c == "u" and prev in ("q", "g") and nxt in VOWELS:
            vowel[i] = False
        elif c == "i" and prev in ("c", "g") and nxt in VOWELS and nxt not in "iì":
            vowel[i] = False
    runs, i = [], 0
    while i < len(letters):
        if not vowel[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(letters) and vowel[j + 1]:
            j += 1
        start = i
        for k in range(i, j):                            # split the run at each hiatus
            if letters[k] in STRONG and letters[k + 1] in STRONG:
                runs.append((start, k + 1))
                start = k + 1
            elif letters[k] in STRONG and letters[k + 1] in "iu" and k + 2 <= j:
                runs.append((start, k + 1))              # gio-ia, ma-ia-le, a-iu-to: an i / u between vowels opens
                start = k + 1                            # the next syllable (buoi, Europa stay one)
        runs.append((start, j + 1))
        i = j + 1
    if len(runs) == 1 and SHORT_HIATUS.match(word):      # via, mia, tua, due
        start, end = runs[0]
        runs = [(start, end - 1), (end - 1, end)]
    return runs


def italian_syllables(word: str) -> int:
    return max(1, len(_nuclei(word))) if any(c in VOWELS for c in word.lower()) else 0


def _words(line: str) -> list[str]:
    return [w for w in WORD.findall(line) if any(c in VOWELS for c in w.lower())]


def italian_line(line: str) -> dict:
    words = _words(line)
    if not words:
        return {"line": line, "syllables": 0}
    counts = [italian_syllables(w) for w in words]
    total = sum(counts)
    joins = []
    for a, b in zip(words, words[1:]):
        end, start = a.lower()[-1], b.lower()
        start = start[1:] if start.startswith("h") else start
        if end in VOWELS and start[:1] in VOWELS:
            joins.append(f"{a} {b}")
    metric = total - len(joins)
    last = words[-1].lower()
    if last[-1] in ACCENTED or counts[-1] == 1:
        ending, metric = "tronca", metric + 1
    elif any(c in ACCENTED for c in last) and len(_nuclei(last)) >= 3 and \
            last.index(next(c for c in last if c in ACCENTED)) < _nuclei(last)[-2][0]:
        ending, metric = "sdrucciola", metric - 1
    else:
        ending = "piana"
    return {"line": line, "grammatical_syllables": total, "synalephas": joins, "ending": ending,
            "metric_syllables": metric, "metre": METRES.get(metric, "")}


def italian_rhyme(word: str) -> str:
    word = word.lower().strip("'’")
    nuclei = _nuclei(word)
    if not nuclei:
        return word
    accents = [i for i, c in enumerate(word) if c in ACCENTED]
    if accents:
        start = accents[-1]
    else:
        start, end = nuclei[-2] if len(nuclei) >= 2 else nuclei[-1]
        for k in range(start, end):                       # the strong vowel of a diphthong carries the stress
            if word[k] in STRONG:
                start = k
                break
    return _plain(word[start:])


# --------------------------------------------------------------------------- #
# English
# --------------------------------------------------------------------------- #

def english_line(line: str) -> dict:
    from engine.domains.arts.writing.readability import syllable_counter

    name, counter = syllable_counter()
    words = WORD.findall(line)
    return {"line": line, "syllables": sum(counter(w) for w in words), "counter": name}


def english_rhyme(word: str) -> str:
    word = re.sub(r"[^a-z]", "", word.lower())
    if len(word) > 2 and word.endswith("e") and word[-2] not in "aeiouy":
        tail = re.search(r"[aeiouy]+[^aeiouy]*e$", word)
    else:
        tail = re.search(r"[aeiouy]+[^aeiouy]*$", word)
    return (tail.group(0) if tail else word).replace("y", "i")


# --------------------------------------------------------------------------- #
# Whole texts
# --------------------------------------------------------------------------- #

def _language(text: str, language: str) -> str:
    if language:
        return language.lower()[:2]
    from engine.domains.arts.writing.text import guess_language

    return guess_language(text) or "it"


def analyse(text: str, language: str = "") -> dict:
    """Per line: syllables (metric for Italian), metre, rhyme letter; per stanza: the rhyme scheme."""
    language = _language(text, language)
    stanzas, current = [], []
    for raw in str(text or "").splitlines():
        if raw.strip():
            current.append(raw.strip())
        elif current:
            stanzas.append(current)
            current = []
    if current:
        stanzas.append(current)
    if not stanzas:
        raise MusicError("no lyrics given")
    result = []
    for lines in stanzas:
        rows, keys, letters = [], {}, []
        for line in lines:
            row = italian_line(line) if language == "it" else english_line(line)
            words = WORD.findall(line)
            key = (italian_rhyme(words[-1]) if language == "it" else english_rhyme(words[-1])) if words else ""
            letter = keys.setdefault(key, chr(ord("A") + len(keys))) if key else "-"
            row["rhyme"] = letter
            row["rhyme_ending"] = key
            letters.append(letter)
            rows.append(row)
        result.append({"scheme": "".join(letters), "lines": rows})
    return {"language": language, "stanzas": result}


def compare_translation(original: str, translation: str, original_language: str = "",
                        translation_language: str = "") -> dict:
    """Line by line syllable counts of a song and its translation: a singable translation keeps them close."""
    a = [line for line in str(original or "").splitlines() if line.strip()]
    b = [line for line in str(translation or "").splitlines() if line.strip()]
    if not a or not b:
        raise MusicError("give both the original and the translation")
    la, lb = _language(original, original_language), _language(translation, translation_language)

    def count(line: str, language: str) -> tuple[int, str]:
        if language == "it":
            row = italian_line(line)
            return row.get("metric_syllables", 0), row.get("ending", "")
        return english_line(line)["syllables"], ""

    rows, off = [], 0
    for index in range(max(len(a), len(b))):
        left = count(a[index], la) if index < len(a) else (0, "")
        right = count(b[index], lb) if index < len(b) else (0, "")
        difference = right[0] - left[0]
        off += difference != 0
        rows.append({"line": index + 1, "original": a[index] if index < len(a) else "",
                     "translation": b[index] if index < len(b) else "", "original_syllables": left[0],
                     "translation_syllables": right[0], "difference": difference,
                     **({"original_ending": left[1]} if left[1] else {}),
                     **({"translation_ending": right[1]} if right[1] else {})})
    return {"original_language": la, "translation_language": lb, "lines_off": off, "lines": rows,
            "note": "Italian counts are metric syllables (synalepha, ending); a sung line can also merge or split "
                    "syllables on held notes."}


# --------------------------------------------------------------------------- #
# LRC
# --------------------------------------------------------------------------- #

def parse_lrc(text: str) -> dict:
    tags, lines, offset_ms = {}, [], 0
    for raw in str(text or "").splitlines():
        line = raw.strip().lstrip("﻿")
        if not line:
            continue
        tag = LRC_TAG.match(line)
        if tag:
            name, value = tag.group(1).lower(), tag.group(2).strip()
            tags[name] = value
            if name == "offset":
                try:
                    offset_ms = int(value)
                except ValueError:
                    pass
            continue
        stamps = list(LRC_TIME.finditer(line))
        if not stamps or stamps[0].start() != 0:
            continue
        lyric = LRC_TIME.sub("", line).strip()
        for stamp in stamps:
            seconds = int(stamp.group(1)) * 60 + float(stamp.group(2).replace(":", "."))
            lines.append({"time_s": round(max(0.0, seconds - offset_ms / 1000.0), 3), "text": lyric})
    lines.sort(key=lambda item: item["time_s"])
    if not lines:
        raise MusicError("no timed line found: an LRC line looks like [01:23.45]text")
    return {"tags": tags, "lines": lines, "offset_applied_ms": offset_ms}


def format_time(seconds: float) -> str:
    centis = int(round(max(0.0, float(seconds)) * 100))
    minutes, centis = divmod(centis, 6000)
    return f"{minutes:02d}:{centis // 100:02d}.{centis % 100:02d}"


def write_lrc(lines: list[dict], title: str = "", artist: str = "", album: str = "", shift_s: float = 0.0) -> str:
    """LRC text of [{"time_s", "text"}] (times shifted by shift_s, sorted, never negative)."""
    out = []
    for name, value in (("ti", title), ("ar", artist), ("al", album)):
        if value:
            out.append(f"[{name}:{value}]")
    out.append("[by:CarlEgid]")
    rows = []
    for item in lines:
        try:
            time = float(item["time_s"]) + float(shift_s)
        except (KeyError, TypeError, ValueError):
            raise MusicError("every line needs time_s (seconds) and text") from None
        rows.append((max(0.0, time), str(item.get("text", "")).replace("\n", " ").strip()))
    rows.sort(key=lambda row: row[0])
    out += [f"[{format_time(time)}]{text}" for time, text in rows]
    return "\n".join(out) + "\n"
