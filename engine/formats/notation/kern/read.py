"""Reading **kern files: tokens, spines and their manipulators, the score built from them."""

from __future__ import annotations

import re
from fractions import Fraction
from pathlib import Path

from engine.formats.notation.model import (
    ELISION, NotationError, Note, Part, Score, Syllable, measures_by_end, measures_from_bars,
)
from engine.formats.common.budget import check_size


MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_SPINES = 128
KERN_TOKEN = re.compile(r"(\d+%\d+|\d+)?(\.*)")
CLEF_TOKENS = {"G2": "treble", "Gv2": "treble_8", "G^2": "treble^8", "F4": "bass", "Fv4": "bass_8", "C3": "alto",
               "C4": "tenor", "C1": "soprano", "F3": "baritone", "X": "percussion"}
KERN_CLEFS = {name: token for token, name in CLEF_TOKENS.items()}
SHARPS = "fcgdaeb"
FLATS = "beadgcf"


def _duration(token: str) -> Fraction | None:
    """The duration (quarter-note beats) of a kern token's reciprocal, None when it has none."""
    match = re.search(r"(\d+)(?:%(\d+))?(\.*)", token)
    if not match:
        return None
    number = int(match.group(1))
    if match.group(2):
        whole = Fraction(int(match.group(2)), number) if number else None
        if whole is None:
            return None
        value = whole * 4
    elif number == 0:
        value = Fraction(8) * (2 ** min(3, len(match.group(1)) - 1))   # 0 = breve, 00 = long, 000 = maxima
    else:
        value = Fraction(4, number)
    dots = min(4, len(match.group(3)))                 # a hostile run of dots would make 2 ** dots explode
    return value * (2 - Fraction(1, 2 ** dots)) if dots else value


def _pitch(token: str) -> int | None:
    match = re.search(r"([a-gA-G])\1*", token)
    if not match:
        return None
    letters = match.group(0)
    step = letters[0].upper()
    octave = 3 + len(letters) if letters[0].islower() else 4 - len(letters)
    after = token[match.end():]
    accidentals = re.match(r"(#+|-+|n)?", after).group(1) or ""
    alter = accidentals.count("#") - accidentals.count("-")
    value = (octave + 1) * 12 + {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[step] + alter
    return value if 0 <= value <= 127 else None


def _key(token: str) -> int:
    inside = token[token.find("[") + 1:token.find("]")] if "[" in token else ""
    sharps = inside.count("#")
    flats = inside.count("-")
    return max(-7, min(7, sharps - flats))


class _Spine:
    def __init__(self, kind: str, owner: int = -1):
        self.kind = kind                     # **kern, **text, **silbe, other
        self.owner = owner                   # kern: its own id; text: the kern spine it belongs to
        self.staff = ""
        self.part = ""
        self.name = ""
        self.clef = ""
        self.verse = 1
        self.voice = 1
        self.busy_until = Fraction(0)
        self.last_note: Note | None = None
        self.ident = 0


def parse_kern(text: str, max_notes: int = 200_000) -> Score:
    score = Score(source_format="Humdrum **kern")
    spines: list[_Spine] = []
    started = False
    counter = 0
    time = Fraction(0)
    notes: dict[int, list[Note]] = {}            # kern spine id -> notes
    spine_info: dict[int, _Spine] = {}
    bars: list[tuple[Fraction, str]] = []
    signatures: list[tuple[Fraction, tuple[int, int]]] = []
    keys: list[tuple[Fraction, tuple[int, bool]]] = []
    tempos: list[tuple[Fraction, float]] = []
    onsets: dict[tuple[int, Fraction], Note] = {}   # (kern spine id, time) -> the note starting there
    lyrics: list[tuple[int, int, Fraction, str]] = []   # (kern spine id, verse, time, token)
    count = 0
    skipped = 0                                  # lines whose field count does not match the spines
    text_verses: dict[int, int] = {}
    decoration = ""
    for raw in text.splitlines():
        line = raw.rstrip("\r")
        if not line:
            continue
        if line.startswith("!!!"):
            key, _, value = line[3:].partition(":")
            key, value = key.strip(), value.strip()
            if key.startswith("OTL") and not score.title:
                score.title = value[:200]
            elif key.startswith("COM") and not score.composer:
                score.composer = value[:200]
            elif key == "system-decoration":
                decoration = value
            continue
        if line.startswith("!!"):
            continue
        fields = line.split("\t")
        if not started:
            if not all(f.startswith("**") for f in fields):
                continue
            for field in fields[:MAX_SPINES]:
                spine = _Spine(field)
                counter += 1
                spine.ident = counter
                if field == "**kern":
                    spine.owner = counter
                    spine_info[counter] = spine
                    notes[counter] = []
                spines.append(spine)
            _attach_texts(spines, text_verses)
            started = True
            continue
        if len(fields) != len(spines):
            if not skipped:
                score.warnings.append(f"Humdrum: a line with {len(fields)} fields for {len(spines)} spines was skipped")
            skipped += 1
            continue
        first = fields[0]
        if first.startswith("!"):
            continue
        if first.startswith("*"):
            if any(f in ("*^", "*v", "*-", "*+", "*x") or f.startswith("**") for f in fields):
                spines, counter = _manipulate(spines, fields, counter, spine_info, notes, text_verses)
                if not spines:
                    break
                continue
            for spine, field in zip(spines, fields):
                if spine.kind != "**kern":
                    continue
                if field.startswith("*staff") and field[6:].strip().isdigit():
                    spine.staff = field[6:].strip()
                elif field.startswith("*part") and field[5:].strip().isdigit():
                    spine.part = field[5:].strip()
                elif field.startswith('*I"'):
                    spine.name = field[3:].strip()[:80]
                elif field.startswith("*clef"):
                    spine.clef = CLEF_TOKENS.get(field[5:], "")
                elif field.startswith("*k["):
                    keys.append((time, (_key(field), False)))
                elif re.fullmatch(r"\*M\d+/\d+", field):
                    top, bottom = field[2:].split("/")
                    if 1 <= int(top) <= 64 and int(bottom) in (1, 2, 4, 8, 16, 32, 64):
                        signatures.append((time, (int(top), int(bottom))))
                elif re.fullmatch(r"\*MM\d+(\.\d+)?", field):
                    bpm = float(field[3:])
                    if 5 <= bpm <= 1000:
                        tempos.append((time, bpm))
                elif re.fullmatch(r"\*[a-gA-G][#-]?:", field) and keys and keys[-1][0] == time:
                    keys[-1] = (time, (keys[-1][1][0], field[1].islower()))
            continue
        if first.startswith("="):
            bars.append((time, first))
            continue
        # a data line
        for spine, field in zip(spines, fields):
            if field == "." or spine.kind not in ("**kern", "**text", "**silbe"):
                continue
            if spine.kind == "**kern":
                note = _kern_event(field, time, spine)
                if note is None:
                    continue
                count += 1
                if count > max_notes:
                    raise NotationError(f"too many notes (limit {max_notes:,})")
                if note.pitches:
                    notes[spine.owner].append(note)
                    onsets.setdefault((spine.owner, time), note)
            elif spine.owner > 0:
                lyrics.append((spine.owner, spine.verse, time, field))
        ends = [s.busy_until for s in spines if s.kind == "**kern" and s.busy_until > time]
        if ends:
            time = min(ends)
    if skipped > 1:
        score.warnings.append(f"Humdrum: {skipped} lines in all were skipped (field count not matching the spines)")
    if not spine_info:
        raise NotationError("no **kern spine in the Humdrum file")
    for owner, verse, at, token in lyrics:
        note = onsets.get((owner, at))
        if note is not None:
            _set_lyric(note, verse, token)
    return _build(score, spine_info, notes, bars, signatures, keys, tempos, time, decoration)


def _attach_texts(spines: list[_Spine], text_verses: dict[int, int]) -> None:
    """A **text / **silbe spine belongs to the nearest **kern spine on its left (the first: verse 1)."""
    owner = -1
    for spine in spines:
        if spine.kind == "**kern":
            owner = spine.owner
        elif spine.kind in ("**text", "**silbe") and spine.owner <= 0 and owner > 0:
            spine.owner = owner
            text_verses[owner] = text_verses.get(owner, 0) + 1
            spine.verse = text_verses[owner]


def _manipulate(spines, fields, counter, spine_info, notes, text_verses):
    """*^ splits a spine (a new voice of the same part), *v joins adjacent ones, *- ends one, ** starts a new one."""
    out: list[_Spine] = []
    index = 0
    while index < len(fields):
        spine, field = spines[index], fields[index]
        if field == "*^":
            out.append(spine)
            twin = _Spine(spine.kind, spine.owner)
            counter += 1
            twin.ident = counter
            twin.staff, twin.name, twin.clef, twin.verse = spine.staff, spine.name, spine.clef, spine.verse
            twin.part = spine.part
            twin.busy_until = spine.busy_until
            if spine.kind == "**kern":
                # the second sub-spine is a new voice of the same part
                twin.owner = counter
                twin.voice = spine.voice + 1
                twin.staff = spine.staff or f"split{spine.owner}"
                spine.staff = twin.staff
                spine_info[counter] = twin
                notes[counter] = []
            out.append(twin)
        elif field == "*v":
            join = index
            while join + 1 < len(fields) and fields[join + 1] == "*v":
                join += 1
            out.append(spine)                # the joined spines continue as the first of them
            index = join
        elif field == "*-":
            pass
        elif field.startswith("**"):
            counter += 1
            fresh = _Spine(field)
            fresh.ident = counter
            if field == "**kern":
                fresh.owner = counter
                spine_info[counter] = fresh
                notes[counter] = []
            out.append(fresh)
        else:
            out.append(spine)
        index += 1
        if len(out) > MAX_SPINES:                 # checked as they are made: a run of *^ lines doubles them
            raise NotationError(f"more than {MAX_SPINES} spines in the Humdrum file")
    _attach_texts(out, text_verses)
    return out, counter


def _kern_event(field: str, time: Fraction, spine: _Spine) -> Note | None:
    """A data token of a **kern spine: a note, a chord, a rest (a note without pitches); None for a grace note."""
    pitches: list[int] = []
    ties: list[int] = []
    duration = None
    tokens = [t for t in field.split(" ") if t]
    if any("q" in t.lower() for t in tokens):
        return None                          # a grace note (q, Q): no time
    for token in tokens:
        value = _duration(token)
        if value is not None and duration is None:
            duration = value
        if "r" in token:
            continue
        pitch = _pitch(token)
        if pitch is None:
            continue
        pitches.append(pitch)
        if "[" in token or "_" in token:
            ties.append(pitch)
    if duration is None or duration <= 0:
        return None
    spine.busy_until = time + duration
    note = Note(time, duration, tuple(sorted(set(pitches))), spine.voice, tuple(sorted(set(ties))))
    spine.last_note = note
    return note


def _set_lyric(note: Note, verse: int, token: str) -> None:
    from engine.formats.notation.lyrics import set_syllable

    text = token.strip()
    if not text or text in ("_", "*"):
        return
    extend = text.endswith("_") and len(text) > 1
    text = text.rstrip("_") if extend else text
    starts_inside = text.startswith("-") and len(text) > 1
    goes_on = text.endswith("-") and len(text) > 1
    text = text[1:] if starts_inside else text
    text = text[:-1] if goes_on else text
    syllabic = ("middle" if goes_on else "end") if starts_inside else ("begin" if goes_on else "single")
    set_syllable(note, verse, Syllable(text.replace(" ", ELISION), syllabic, extend))


def _build(score: Score, spine_info, notes, bars, signatures, keys, tempos, end: Fraction,
           decoration: str = "") -> Score:
    # parts: kern spines sharing a staff number (or split from one spine) are voices of one staff; staves sharing a
    # *partN are one part (a piano's two staves)
    staves: dict[str, list[int]] = {}
    for ident, spine in spine_info.items():
        staves.setdefault(spine.staff or f"spine{ident}", []).append(ident)
    by_part: dict[str, list[str]] = {}
    for key, idents in staves.items():
        label = spine_info[idents[0]].part
        by_part.setdefault(label or f"staff:{key}", []).append(key)
    parts: list[Part] = []
    staff_part: dict[str, int] = {}
    for label, keys_of_part in by_part.items():
        # the staves of a part, top first (*staff1 is the top staff)
        ordered = sorted(keys_of_part, key=lambda k: int(k) if k.isdigit() else 0)
        first = spine_info[staves[ordered[0]][0]]
        name = first.name or (f"Staff {first.staff}" if first.staff.isdigit() else f"Part {len(parts) + 1}")
        part = Part(name, clef=first.clef if len(ordered) == 1 else "", staves=2 if len(ordered) >= 2 else 1)
        for staff_index, key in enumerate(ordered[:2], 1):
            for voice, ident in enumerate(staves[key], 1):
                for note in notes[ident]:
                    note.voice = min(4, voice)
                    note.staff = staff_index if part.staves == 2 else 0
                    part.notes.append(note)
            staff_part[key] = len(parts)
        part.notes.sort(key=lambda n: (n.start, n.voice))
        parts.append(part)
    count = len(parts)
    score.parts = list(reversed(parts))               # Humdrum: the lowest staff first
    score.groups = _decoration_groups(decoration, {k: count - 1 - v for k, v in staff_part.items()})
    end = max([end] + [n.end for p in score.parts for n in p.notes])
    positions = [at for at, _ in bars]
    if not signatures:
        signatures = [(Fraction(0), (4, 4))]
    score.measures = measures_from_bars(end, positions, signatures, keys, tempos)
    starts = {m.start: m for m in score.measures}
    ends = measures_by_end(score.measures)
    for at, token in bars:
        if ":|" in token or ":!" in token:
            if at in ends:
                ends[at].repeat_end = 2
        if "|:" in token or "!:" in token:
            if at in starts:
                starts[at].repeat_start = True
        number = re.match(r"=+(\d+)", token)
        if number and at in starts:
            starts[at].number = number.group(1)
    measures = score.measures
    if len(measures) > 1 and not any(at == 0 and re.match(r"=+\d", token) for at, token in bars) \
            and measures[0].length < measures[0].nominal and measures[1].number.isdigit():
        measures[0].number = str(int(measures[1].number) - 1)            # a pickup before "=1" is measure 0
    return score


def _decoration_groups(text: str, staff_part: dict[str, int]):
    """The brackets [ ] and braces { } of a !!!system-decoration record ("[s1,s2]{s3,s4}"), as part ranges."""
    from engine.formats.notation.model import StaffGroup

    groups = []
    stack: list[tuple[str, list[int]]] = []
    for match in re.finditer(r"[\[\]{}()<>]|\*?s(?:taff)?(\d+)", text):
        token = match.group(1) or match.group(0)
        if token in ("[", "{"):
            stack.append((token, []))
        elif token in ("]", "}") and stack:
            opener, members = stack.pop()
            if members and opener == ("[" if token == "]" else "{"):
                first, last = min(members), max(members)
                if not (opener == "{" and first == last):
                    groups.append(StaffGroup(first, last, "bracket" if opener == "[" else "brace"))
            if stack:
                stack[-1][1].extend(members)
        elif token.isdigit() and token in staff_part and stack:
            stack[-1][1].append(staff_part[token])
    return sorted(groups, key=lambda g: (g.first, -g.last))


def read_kern(path: Path, max_notes: int = 200_000) -> Score:
    path = Path(path)
    check_size(path, MAX_FILE_BYTES, NotationError, "file too large ({size:,} bytes, limit {limit:,})")
    data = path.read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    return parse_kern(text, max_notes)
