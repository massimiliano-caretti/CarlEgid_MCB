"""
Vocal parts and choir layouts.

Voice roles: a part (or a voice of a shared staff) is a soprano, mezzo-soprano, alto, tenor, baritone or bass when
its name says so (several languages, also "S." "A." "T." "B." and "Soprano 1"); voice_ranges() gives each voice of a
part its lowest and highest note, its tessitura (where the singing mostly lies: the pitches between the 10th and the
90th percentile weighted by duration) and the notes outside the usual range of its role (the common choral ranges
below; a solo singer goes further, so it is a hint, not an error).

choir_layout(): the soprano, alto, tenor and bass parts of a score laid out as
  - 2 staves ("satb-2", closed score): soprano and alto on a treble staff (voices 1 and 2), tenor and bass on a bass
    staff, joined by a bracket;
  - 4 staves ("satb-4", open score): one staff each, the tenor in the treble clef sounding an octave lower;
and optionally a piano reduction under the choir (a grand staff: soprano + alto on the upper staff, tenor + bass on
the lower one, without lyrics, joined by a brace). Other parts (instruments) stay after the choir. The roles come from
the part names; four unnamed parts are taken from the highest to the lowest.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from fractions import Fraction

from engine.formats.notation.model import NotationError, Note, Part, Score, StaffGroup

ROLES = ("soprano", "mezzo", "alto", "tenor", "baritone", "bass")
ROLE_LABELS = {"soprano": "Soprano", "mezzo": "Mezzo-soprano", "alto": "Alto", "tenor": "Tenor",
               "baritone": "Baritone", "bass": "Bass"}
# Words naming a role (lower case, compared with the words of a part name)
ROLE_WORDS = {
    "soprano": ("soprano", "soprani", "sopranos", "sopran", "sopr", "sop", "s", "canto", "cantus", "dessus",
                "discantus", "tiple", "сопрано", "女高音", "ソプラノ", "sopraan"),
    "mezzo": ("mezzo", "mezzosoprano", "mezzo-soprano", "mezzosopran", "mezzo-sopran", "меццо"),
    "alto": ("alto", "alti", "altos", "alt", "a", "contralto", "contralti", "altus", "haute-contre", "альт", "女低音",
             "アルト", "contr"),
    "tenor": ("tenor", "tenore", "tenori", "tenors", "ténor", "ténors", "t", "ten", "тенор", "男高音", "テノール"),
    "baritone": ("baritone", "baritono", "baritoni", "bariton", "baryton", "barítono", "bar", "баритон"),
    "bass": ("bass", "basso", "bassi", "basses", "basse", "bajo", "bajos", "baixo", "b", "bas", "bassus", "бас",
             "男低音", "バス"),
}
# The usual range of each role in a choir (MIDI numbers): soprano C4-A5, mezzo A3-F5, alto F3-D5, tenor C3-A4,
# baritone A2-F4, bass E2-E4
USUAL_RANGES = {"soprano": (60, 81), "mezzo": (57, 77), "alto": (53, 74), "tenor": (48, 69), "baritone": (45, 65),
                "bass": (40, 64)}
CHOIR_LAYOUTS = ("satb-2", "satb-4")
TESSITURA_LOW, TESSITURA_HIGH = 0.10, 0.90


def roles_in_name(name: str) -> list[str]:
    """The voice roles a part name names, in order ("Soprano/Alto" -> soprano, alto; "Violin" -> none)."""
    words = [w for w in re.split(r"[\s/,;&+.()\-_:]+|(?<=\D)(?=\d)", str(name).lower()) if w and not w.isdigit()]
    if words and words[0] == "mezzo" and len(words) > 1 and words[1] in ("soprano", "sopran"):
        words = ["mezzo"] + words[2:]
    found = []
    single_letters = all(len(w) == 1 for w in words)
    for word in words:
        if len(word) == 1 and not single_letters:
            continue                          # "A" alone is a role only in "S A T B" style names
        for role, names in ROLE_WORDS.items():
            if word in names:
                found.append(role)
                break
    return found


def role_of(name: str) -> str:
    roles = roles_in_name(name)
    return roles[0] if len(roles) == 1 else ""


@dataclass
class VoiceRange:
    name: str
    role: str                                 # "" when the name names no voice role
    lowest: int
    highest: int
    tessitura: tuple[int, int]
    notes: int
    outside: int                              # notes outside the usual range of the role (0 without a role)


def _weighted_percentile(items: list[tuple[int, Fraction]], fraction: float) -> int:
    total = sum(weight for _, weight in items)
    if total <= 0:
        return items[0][0]
    running = Fraction(0)
    for pitch, weight in items:
        running += weight
        if running >= total * Fraction(fraction).limit_denominator(1000):
            return pitch
    return items[-1][0]


def voice_names_of(part: Part) -> dict[int, str]:
    """The name of each voice of a part: its voice names, the roles of a "Soprano/Alto" name, else the part name."""
    voices = sorted({n.voice for n in part.notes}) or [1]
    names = dict(part.voice_names)
    split = [w.strip() for w in re.split(r"\s*/\s*|\s*&\s*|\s+and\s+|\s+e\s+|\s+und\s+|\s+et\s+", part.name) if w.strip()]
    if len(split) == len(voices) > 1:
        for voice, name in zip(voices, split):
            names.setdefault(voice, name)
    for voice in voices:
        names.setdefault(voice, part.name if len(voices) == 1 else f"{part.name} (voice {voice})")
    return names


def voice_ranges(part: Part) -> list[VoiceRange]:
    """Range, tessitura and the notes outside the usual range of each voice of a (pitched) part."""
    if part.drums:
        return []
    names = voice_names_of(part)
    out = []
    for voice in sorted({n.voice for n in part.notes}):
        notes = [n for n in part.notes if n.voice == voice]
        # the melody of the voice: the top note of a chord for upper voices, every pitch otherwise
        items = sorted((p, n.duration) for n in notes for p in n.pitches)
        if not items:
            continue
        name = names.get(voice, part.name)
        role = role_of(name) or (role_of(part.name) if len({n.voice for n in part.notes}) == 1 else "")
        low, high = USUAL_RANGES.get(role, (0, 127))
        outside = sum(1 for n in notes if any(p < low or p > high for p in n.pitches)) if role else 0
        out.append(VoiceRange(name, role, items[0][0], items[-1][0],
                              (_weighted_percentile(items, TESSITURA_LOW), _weighted_percentile(items, TESSITURA_HIGH)),
                              len(notes), outside))
    return out


def is_vocal(score: Score) -> bool:
    """A score with voice parts (names naming voice roles) or lyrics."""
    from engine.formats.notation.lyrics import syllables_of

    return any(roles_in_name(p.name) or p.voice_names for p in score.parts) or \
        any(syllables_of(n) for p in score.parts for n in p.notes)


# ---------------------------------------------------------------------------
# Layouts
# ---------------------------------------------------------------------------

def _satb_parts(score: Score) -> dict[str, list[tuple[int, int]]]:
    """role -> [(part index, voice)] for the soprano, alto, tenor and bass lines of the score."""
    found: dict[str, list[tuple[int, int]]] = {}
    for index, part in enumerate(score.parts):
        if part.drums:
            continue
        names = voice_names_of(part)
        voices = sorted({n.voice for n in part.notes}) or [1]
        for voice in voices:
            role = role_of(names.get(voice, "")) or (role_of(part.name) if len(voices) == 1 else "")
            role = {"mezzo": "soprano", "baritone": "bass"}.get(role, role)
            if role:
                found.setdefault(role, []).append((index, voice))
    pitched = [i for i, p in enumerate(score.parts) if not p.drums]
    if not found and len(pitched) == 4:
        # four unnamed parts: from the highest to the lowest
        mean = {i: (sum(p for n in score.parts[i].notes for p in n.pitches) /
                    max(1, sum(len(n.pitches) for n in score.parts[i].notes))) for i in pitched}
        for role, index in zip(("soprano", "alto", "tenor", "bass"), sorted(pitched, key=lambda i: -mean[i])):
            found[role] = [(index, voice) for voice in sorted({n.voice for n in score.parts[index].notes}) or [1]]
    return found


def _line(score: Score, sources: list[tuple[int, int]], voice: int, keep_lyrics: bool = True) -> list[Note]:
    notes = []
    for index, source_voice in sources:
        for note in score.parts[index].notes:
            if note.voice == source_voice:
                copy = replace(note, voice=voice, staff=0)
                if not keep_lyrics:
                    copy.verses, copy.lyric = (), ""
                notes.append(copy)
    return notes


def choir_layout(score: Score, layout: str = "satb-2", piano_reduction: bool = False) -> Score:
    """
    A new Score with the choir laid out on 2 or 4 staves (and a piano reduction when asked); NotationError when the
    score has no soprano / alto / tenor / bass lines to lay out.
    """
    layout = str(layout or "").lower().replace("_", "-").replace(" ", "")
    if layout in ("2", "satb2", "closed", "2-staves", "satb-2"):
        layout = "satb-2"
    elif layout in ("4", "satb4", "open", "4-staves", "satb-4"):
        layout = "satb-4"
    elif layout not in ("", "as-is", "none"):
        raise NotationError(f"layout '{layout}' unknown (use satb-2, satb-4)")
    roles = _satb_parts(score)
    if len(roles) < 2:
        raise NotationError("no soprano / alto / tenor / bass parts to lay out (name the parts Soprano, Alto, Tenor, "
                            "Bass)")
    used = {index for sources in roles.values() for index, _ in sources}
    out = replace(score, parts=[], groups=[], warnings=list(score.warnings))
    if layout == "satb-4" or layout in ("", "as-is", "none"):
        for role in ("soprano", "alto", "tenor", "bass"):
            if role not in roles:
                continue
            first = score.parts[roles[role][0][0]]
            clef = {"soprano": "treble", "alto": "treble", "tenor": "treble_8", "bass": "bass"}[role]
            name = first.name if role_of(first.name) == role else ROLE_LABELS[role]
            out.parts.append(Part(name, first.program, False, _line(score, roles[role], 1), first.instrument or name,
                                  clef=clef, chords=list(first.chords) if not out.parts else []))
    else:
        for upper, lower, clef in (("soprano", "alto", "treble"), ("tenor", "bass", "bass")):
            present = [r for r in (upper, lower) if r in roles]
            if not present:
                continue
            notes: list[Note] = []
            names: dict[int, str] = {}
            for voice, role in enumerate(present, 1):
                notes += _line(score, roles[role], voice)
                names[voice] = ROLE_LABELS[role]
            first = score.parts[roles[present[0]][0][0]]
            out.parts.append(Part("/".join(names.values()), first.program, False,
                                  sorted(notes, key=lambda n: (n.start, n.voice)), first.instrument or "Choir",
                                  clef=clef, chords=list(first.chords) if not out.parts else [], voice_names=names))
    choir_count = len(out.parts)
    out.groups.append(StaffGroup(0, choir_count - 1, "bracket", "Choir"))
    if piano_reduction:
        notes = []
        for staff, pair in ((1, ("soprano", "alto")), (2, ("tenor", "bass"))):
            for voice, role in enumerate([r for r in pair if r in roles], 1):
                for note in _line(score, roles[role], voice, keep_lyrics=False):
                    note.staff = staff
                    notes.append(note)
        out.parts.append(Part("Piano (reduction)", 0, False, sorted(notes, key=lambda n: (n.start, n.staff, n.voice)),
                              "Piano", staves=2))
        out.groups.append(StaffGroup(choir_count, choir_count, "brace", ""))
    for index, part in enumerate(score.parts):
        if index not in used:
            out.parts.append(part)
    return out
