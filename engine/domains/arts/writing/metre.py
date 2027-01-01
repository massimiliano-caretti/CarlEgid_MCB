"""
Metre and prosody of a poem for the writing agent, reusing the lyrics engine of the Music agent
(engine/domains/arts/music/lyrics.py: Italian METRIC syllables with synalepha, line endings, metre names; English syllable counts;
rhyme letters and the scheme of each stanza). On top of it, the whole poem: how many lines have each metre, the
stanza shape, and the closed forms recognised from the computed counts and schemes:

  sonetto / sonnet            14 lines: Italian 4 + 4 + 3 + 3 endecasillabi (quartine ABAB / ABBA), English 14 lines
                              of about ten syllables ending in a couplet (…GG)
  ottava rima                 8-line stanzas ABABABCC
  terza rima (terzina         3-line stanzas chained ABA BCB CDC
  dantesca)
  quartine / distici          stanzas of four / two lines

Nothing is guessed by the model: the form is named only when the computed counts and schemes fit it, and the lines
that break the metre are listed.
"""

from __future__ import annotations

from collections import Counter

from engine.domains.arts.music import lyrics


def _lines(analysis: dict) -> list[dict]:
    return [line for stanza in analysis["stanzas"] for line in stanza["lines"]]


def _count(line: dict) -> int:
    return int(line.get("metric_syllables") or line.get("syllables") or 0)


def _forms(analysis: dict) -> list[str]:
    stanzas = analysis["stanzas"]
    shape = [len(s["lines"]) for s in stanzas]
    lines = _lines(analysis)
    italian = analysis["language"] == "it"
    forms = []
    elevens = sum(1 for line in lines if line.get("metre") == "endecasillabo")
    if italian and shape == [4, 4, 3, 3] and elevens >= 12:
        quatrains = stanzas[0]["scheme"] + stanzas[1]["scheme"]
        kind = ("a rime alternate" if quatrains == "ABABABAB" else "a rime incrociate" if quatrains == "ABBAABBA"
                else "con schema " + quatrains)
        forms.append(f"sonetto (4 + 4 + 3 + 3 endecasillabi, quartine {kind})")
    elif len(lines) == 14 and not italian:
        scheme = "".join(s["scheme"] for s in stanzas)
        tens = sum(1 for line in lines if 9 <= _count(line) <= 11)
        if tens >= 12 and len(scheme) == 14 and scheme[-1] == scheme[-2] != "-":
            forms.append("sonnet (14 lines of about ten syllables ending in a rhyming couplet: Shakespearean shape)")
        elif tens >= 12:
            forms.append("sonnet shape (14 lines of about ten syllables)")
    if stanzas and all(len(s["lines"]) == 8 and s["scheme"] == "ABABABCC" for s in stanzas):
        forms.append("ottava rima (ABABABCC)")
    if len(stanzas) >= 2 and all(len(s["lines"]) == 3 for s in stanzas[:-1]):
        endings = [[line["rhyme_ending"] for line in s["lines"]] for s in stanzas]
        chained = all(a[0] == a[2] and a[1] in (b[0], b[2]) for a, b in zip(endings, endings[1:]) if len(a) == 3)
        if chained:
            forms.append("terza rima / terzina dantesca (ABA BCB CDC ...)")
    if not forms and len(set(shape)) == 1 and shape[0] in (2, 4) and len(shape) > 1:
        forms.append({2: "distici", 4: "quartine"}[shape[0]] + f" ({len(shape)} stanzas)")
    return forms


def scan(text: str, language: str = "") -> dict:
    """The lyrics analysis of every line plus the poem-level summary (metres, stanza shape, forms, irregular lines)."""
    analysis = lyrics.analyse(text, language)
    lines = _lines(analysis)
    metres = Counter(line.get("metre") or f"{_count(line)} syllables" for line in lines)
    main, _ = metres.most_common(1)[0]
    irregular = [{"line": line["line"], "syllables": _count(line), "metre": line.get("metre", "")}
                 for line in lines if (line.get("metre") or f"{_count(line)} syllables") != main]
    return {"language": analysis["language"], "lines": len(lines),
            "stanza_shape": [len(s["lines"]) for s in analysis["stanzas"]],
            "schemes": [s["scheme"] for s in analysis["stanzas"]], "metres": dict(metres.most_common()),
            "forms": _forms(analysis) or ["no closed form recognised (free verse or a form not listed)"],
            "lines_off_the_main_metre": irregular[:40], "detail": analysis,
            "method": ("Italian: metric syllables with synalepha and the line ending (piana / tronca / sdrucciola "
                       "when accented); English: syllable counts (stress not computed); rhymes from the last "
                       "stressed vowel (Italian) or the last vowel group (English)")}
