"""Reading an MEI file into a Score: the reader of sections, staves, layers, notes and lyrics."""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree

from engine.formats.notation.lyrics import set_syllable
from engine.formats.notation.model import (
    ELISION, MAX_MEASURES, Measure, NotationError, Note, Part, Score, ScoreBuilder, StaffGroup, Syllable,
    key_alterations, midi_pitch, parse_fraction,
)
from engine.formats.common.budget import check_size

from engine.formats.notation.mei.common import (
    ACCIDENTALS, CONTAINERS, DURATIONS, MAX_FILE_BYTES, WORDPOS, _children, _clef_name, _definition, _first, _int,
    _label, _local,
)


class _Reader:
    def __init__(self, root: ElementTree.Element, max_notes: int):
        self.root = root
        self.builder = ScoreBuilder("MEI", max_notes)
        self.score = self.builder.score
        self.staff_part: dict[str, tuple[int, int]] = {}      # staff n -> (part index, staff of that part)
        self.key = 0
        self.meter: tuple[int, int] = (4, 4)
        self.measure_index = self.rest_measures = 0             # measures so far, measures of a multiRest here
        self.groups: list[StaffGroup] = []
        self.repeat_follows = False                           # rptboth: the next measure starts a repeat

    def read(self) -> Score:
        self.header()
        score_element = _first(self.root, "score")
        if score_element is None:
            raise NotationError("the MEI file has no <score> (only a header, or parts / facsimile only)")
        first_def = _first(score_element, "scoreDef")
        if first_def is None:
            raise NotationError("the MEI score has no <scoreDef> (no staves defined)")
        self.score_def(first_def, initial=True)
        for section in [c for c in score_element if _local(c.tag) in ("section", "ending")]:
            self.section(section, ())
        if not self.score.parts:
            raise NotationError("the MEI score defines no staff")
        score = self.builder.finish()
        score.groups = [g for g in self.groups if g.last < len(score.parts)]
        return score

    def header(self) -> None:
        head = _first(self.root, "meiHead")
        if head is None:
            return
        title = _first(head, "title")
        if title is not None:
            self.score.title = " ".join("".join(title.itertext()).split())[:200]
        for element in head.iter():
            name = _local(element.tag)
            if name == "composer" or (name in ("persName", "name") and (element.get("role") or "").lower() == "composer"):
                text = " ".join("".join(element.itertext()).split())
                if text:
                    self.score.composer = text[:200]
                    break

    # definitions -------------------------------------------------------------
    def score_def(self, element: ElementTree.Element, initial: bool = False) -> None:
        values = _definition(element)
        measure = self.builder.measure(self.measure_index)
        if "key" in values:
            self.key = values["key"][0]
            measure.key = values["key"]
        if "meter" in values:
            self.meter = values["meter"]
            measure.time = values["meter"]
        group = next((c for c in element if _local(c.tag) == "staffGrp"), None)
        if group is not None and initial:
            self.staff_group(group, top=True)
        for staff_def in element.iter():
            if _local(staff_def.tag) == "staffDef" and not initial:
                self.staff_def_change(staff_def)

    def staff_group(self, group: ElementTree.Element, top: bool = False) -> None:
        children = [c for c in group if _local(c.tag) in ("staffDef", "staffGrp")]
        defs = [c for c in children if _local(c.tag) == "staffDef"]
        symbol = group.get("symbol") or ""
        label = _label(group)
        grand = (symbol == "brace" and len(children) == 2 and len(defs) == 2 and not any(_label(d) for d in defs[1:]))
        first = len(self.score.parts)
        if grand:
            values = _definition(defs[0])
            part = Part(label or _label(defs[0]) or f"Staff {defs[0].get('n')}", staves=2)
            index = self.builder.add_part(part)
            for number, staff_def in enumerate(defs, 1):
                self.staff_part[staff_def.get("n") or str(index + number)] = (index, number)
            self.apply_definition(values, index)
            part.clef = ""
        else:
            for child in children:
                if _local(child.tag) == "staffGrp":
                    self.staff_group(child)
                    continue
                values = _definition(child)
                part = Part(_label(child) or f"Staff {child.get('n') or len(self.score.parts) + 1}")
                index = self.builder.add_part(part)
                self.staff_part[child.get("n") or str(index + 1)] = (index, 0)
                self.apply_definition(values, index)
        last = len(self.score.parts) - 1
        if not top and symbol in ("bracket", "brace", "line", "bracketsq") and last >= first and not (grand and first == last):
            self.groups.append(StaffGroup(first, last, "bracket" if symbol == "bracketsq" else symbol, label,
                                          group.get("bar.thru", "true") != "false"))
        elif top and symbol in ("bracket", "brace") and last > first:
            self.groups.append(StaffGroup(first, last, symbol, label, group.get("bar.thru", "true") != "false"))

    def apply_definition(self, values: dict, part_index: int) -> None:
        if "program" in values:
            self.score.parts[part_index].program = values["program"]
        if values.get("drums"):
            self.score.parts[part_index].drums = True
        if "clef" in values:
            self.score.parts[part_index].clef = _clef_name(values["clef"])
            if values["clef"][0].lower() == "perc":
                self.score.parts[part_index].drums = True
        measure = self.builder.measure(0)
        if "key" in values and measure.key is None:
            self.key = values["key"][0]
            measure.key = values["key"]
        if "meter" in values and part_index == 0:
            self.meter = values["meter"]
            measure.time = values["meter"]

    def staff_def_change(self, staff_def: ElementTree.Element) -> None:
        values = _definition(staff_def)
        measure = self.builder.measure(self.measure_index)
        if "key" in values:
            self.key = values["key"][0]
            measure.key = values["key"]
        if "meter" in values:
            self.meter = values["meter"]
            measure.time = values["meter"]

    # music ------------------------------------------------------------------
    def section(self, element: ElementTree.Element, ending: tuple[int, ...]) -> None:
        for child in element:
            name = _local(child.tag)
            if name == "measure":
                self.measure(child, ending)
            elif name == "scoreDef":
                self.score_def(child)
            elif name == "staffDef":
                self.staff_def_change(child)
            elif name == "ending":
                numbers = tuple(_int(x) for x in (child.get("n") or "1").replace(",", " ").replace(".", " ").split()
                                if _int(x) > 0) or (1,)
                self.section(child, numbers)
            elif name in ("section", "expansion"):
                self.section(child, ending)

    def measure(self, element: ElementTree.Element, ending: tuple[int, ...]) -> None:
        index = self.measure_index
        measure = self.builder.measure(index)
        measure.number = element.get("n") or measure.number
        if ending:
            measure.endings = ending
        if element.get("left") in ("rptstart", "rptboth") or self.repeat_follows:
            measure.repeat_start = True
        if element.get("right") in ("rptend", "rptboth"):
            measure.repeat_end = 2
        self.repeat_follows = element.get("right") == "rptboth"
        for child in element:
            name = _local(child.tag)
            if name == "staff":
                self.staff(child, index)
            elif name == "harm":
                self.harm(child, index)
            elif name == "tempo":
                self.tempo(child, measure)
        self.measure_index, self.rest_measures = self.measure_index + max(1, self.rest_measures), 0

    def _offset(self, tstamp) -> Fraction:
        beat = parse_fraction(tstamp)
        if beat is None:
            return Fraction(0)
        return max(Fraction(0), (beat.limit_denominator(960) - 1) * Fraction(4, self.meter[1]))

    def harm(self, element: ElementTree.Element, index: int) -> None:
        text = " ".join("".join(element.itertext()).split())
        staff = (element.get("staff") or "1").split()[0]
        part = self.staff_part.get(staff, (0, 0))[0]
        if text and self.score.parts:
            self.builder.chord_symbol(part, index, self._offset(element.get("tstamp") or "1"), text)

    def tempo(self, element: ElementTree.Element, measure: Measure) -> None:
        bpm = float(parse_fraction(element.get("midi.bpm")) or 0)    # 92.5 was cut to 92 (review 2026-10-29)
        if not bpm and element.get("mm"):
            unit = DURATIONS.get((element.get("mm.unit") or "4").strip(), Fraction(1))
            if element.get("mm.dots"):
                unit *= Fraction(3, 2)
            mm = parse_fraction(element.get("mm"))
            bpm = float(mm * unit) if mm is not None else None
        if bpm and 5 <= bpm <= 1000:
            offset = self._offset(element.get("tstamp") or "1")
            measure.tempos = [t for t in measure.tempos if t[0] != offset] + [(offset, bpm)]

    def staff(self, element: ElementTree.Element, index: int) -> None:
        staff_number = element.get("n") or "1"
        if staff_number not in self.staff_part:
            part = Part(f"Staff {staff_number}")
            self.staff_part[staff_number] = (self.builder.add_part(part), 0)
        part_index, staff_of_part = self.staff_part[staff_number]
        for layer in _children(element, "layer"):
            voice = max(1, min(4, _int(layer.get("n"), 1)))
            state = {"position": Fraction(0), "accidentals": {}, "factor": Fraction(1)}
            self.layer_items(layer, part_index, staff_of_part, index, voice, state)

    def layer_items(self, element, part_index: int, staff: int, index: int, voice: int, state: dict) -> None:
        for child in element:
            name = _local(child.tag)
            if name == "note":
                self.note([child], child, part_index, staff, index, voice, state)
            elif name == "chord":
                notes = [n for n in child.iter() if _local(n.tag) == "note"]
                if notes:
                    self.note(notes, child, part_index, staff, index, voice, state)
            elif name in ("rest", "space"):
                state["position"] += self.length(child, state)
                self.builder.reach(index, state["position"])
            elif name in ("mRest", "mSpace", "multiRest"):
                count = max(1, _int(child.get("num"), 1)) if name == "multiRest" else 1  # 8 (review 2026-10-29)
                for k in range(min(count, MAX_MEASURES + 1)):
                    self.builder.reach(index + k, self.builder.measure(index + k).nominal)
                state["position"] += self.builder.measure(index).nominal
                self.rest_measures = max(self.rest_measures, count)
            elif name == "tuplet":
                num, numbase = _int(child.get("num"), 3), _int(child.get("numbase"), 2)
                saved = state["factor"]
                if num > 0 and numbase > 0:
                    state["factor"] = saved * Fraction(numbase, num)
                self.layer_items(child, part_index, staff, index, voice, state)
                state["factor"] = saved
            elif name in CONTAINERS:
                self.layer_items(child, part_index, staff, index, voice, state)

    def length(self, element, state: dict) -> Fraction:
        base = DURATIONS.get((element.get("dur") or "4").strip(), Fraction(1))
        dots = _int(element.get("dots"), 0)
        value = base * (2 - Fraction(1, 2 ** max(0, min(4, dots))))
        return value * state["factor"]

    def pitch(self, note: ElementTree.Element, state: dict) -> int | None:
        step = (note.get("pname") or "").upper()
        if step not in ("C", "D", "E", "F", "G", "A", "B"):
            return None
        octave = _int(note.get("oct"), 4)
        written = note.get("accid")
        gestural = note.get("accid.ges")
        for child in note:
            if _local(child.tag) == "accid":
                written = written or child.get("accid")
                gestural = gestural or child.get("accid.ges")
        if written in ACCIDENTALS:
            alter = ACCIDENTALS[written]
            state["accidentals"][(step, octave)] = alter
        elif gestural in ACCIDENTALS:
            alter = ACCIDENTALS[gestural]
        else:
            alter = state["accidentals"].get((step, octave), key_alterations(self.key).get(step, 0))
        value = midi_pitch(step, alter, octave)
        return value if 0 <= value <= 127 else None

    def note(self, notes, holder, part_index: int, staff: int, index: int, voice: int, state: dict) -> None:
        if holder.get("grace") or any(n.get("grace") for n in notes):
            return
        length = self.length(holder, state)
        offset = state["position"]
        state["position"] += length
        self.builder.reach(index, state["position"])
        pitches, ties = [], []
        for element in notes:
            pitch = self.pitch(element, state)
            if pitch is None:
                continue
            pitches.append(pitch)
            if (element.get("tie") or holder.get("tie") or "") in ("i", "m"):
                ties.append(pitch)
        if not pitches:
            return
        made = Note(offset, length, tuple(sorted(set(pitches))), voice, tuple(sorted(set(ties))), staff=staff)
        for verse in [v for element in [holder, *notes] for v in element.iter() if _local(v.tag) == "verse"]:
            number = _int(verse.get("n"), 1)
            syllable = _syllable(verse)
            if syllable and 1 <= number <= 12 and (number > len(made.verses) or made.verses[number - 1] is None):
                set_syllable(made, number, syllable)
        self.builder.note(part_index, index, offset, made)


def _syllable(verse: ElementTree.Element) -> Syllable | None:
    syls = [s for s in verse.iter() if _local(s.tag) == "syl"]
    if not syls:
        return None
    texts = [" ".join("".join(s.itertext()).split()) for s in syls]
    if not any(texts):
        return None
    first, last = syls[0], syls[-1]
    wordpos = WORDPOS.get(first.get("wordpos") or "", "")
    last_pos = WORDPOS.get(last.get("wordpos") or "", "")
    con = last.get("con") or ""
    syllabic = wordpos or "single"
    if len(syls) > 1:
        # an elision: the place in the word comes from the first syllable's start and the last one's end
        starts = wordpos in ("middle", "end")
        goes_on = last_pos in ("begin", "middle") or con == "d"
        syllabic = ("middle" if goes_on else "end") if starts else ("begin" if goes_on else "single")
    elif con == "d" and syllabic == "single":
        syllabic = "begin"
    return Syllable(ELISION.join(t for t in texts if t), syllabic, con == "u")


def parse_mei(data: bytes, max_notes: int = 200_000) -> Score:
    from engine.formats.common.safety import UnsafeDocument, safe_xml

    try:
        root = safe_xml(data)
    except UnsafeDocument as exc:
        raise NotationError(str(exc)) from exc
    except ElementTree.ParseError as exc:
        raise NotationError(f"the MEI file is not well formed: {exc}") from exc
    if _local(root.tag) not in ("mei", "meiCorpus", "music"):
        raise NotationError(f"not an MEI file (root element <{_local(root.tag)}>)")
    return _Reader(root, max_notes).read()


def read_mei(path: Path, max_notes: int = 200_000) -> Score:
    path = Path(path)
    check_size(path, MAX_FILE_BYTES, NotationError, "file too large ({size:,} bytes, limit {limit:,})")
    return parse_mei(path.read_bytes(), max_notes)
