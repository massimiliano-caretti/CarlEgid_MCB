"""Writing a Score as MusicXML (parts, divisions, tablature staves, harmonies, lyrics)."""

from __future__ import annotations

import bisect
import math
from fractions import Fraction

from engine.formats.notation.layout import CLEFS, Event, clef_name, measure_events, staff_parts
from engine.formats.notation.model import (
    ELISION, Measure, Part, Score, StaffGroup, Syllable, bpm_text, XML_FORBIDDEN, notation_of, spell, split_duration,
)

from engine.formats.notation.musicxml.common import KIND_OF_SUFFIX


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def _divisions(score: Score) -> int:
    denominators = {1}
    for measure in score.measures:
        denominators.add(measure.length.denominator)
        denominators.update(offset.denominator for offset, _ in measure.tempos)
    for part in score.parts:
        for note in part.notes:
            denominators.add(note.start.denominator)
            denominators.add(note.duration.denominator)
        denominators.update(chord.start.denominator for chord in part.chords)
    value = 1
    for denominator in denominators:
        value = value * denominator // math.gcd(value, denominator)
        if value > 100_000:
            return 960                      # absurd denominators: rounded to 960 per quarter
    return value


def _esc(text: str) -> str:
    """Text for an XML element or attribute: escaped, and without the characters XML 1.0 forbids (control codes a
    title read from another format may carry would make the whole file unreadable)."""
    text = XML_FORBIDDEN.sub("", str(text))
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _clef(part: Part) -> tuple[str, int]:
    if part.drums:
        return "percussion", 2
    if part.tuning:                         # fretted: by the open strings (a bass reads in F, a guitar in G)
        return ("F", 4) if sum(part.tuning) / len(part.tuning) < 45 else ("G", 2)
    sign, line, _ = CLEFS[clef_name(part)]
    return sign, line


def _clef_xml(name: str, number: int = 0) -> str:
    sign, line, octave = CLEFS.get(name, CLEFS["treble"])
    attribute = f' number="{number}"' if number else ""
    change = f"<clef-octave-change>{octave}</clef-octave-change>" if octave else ""
    return f"<clef{attribute}><sign>{sign}</sign><line>{line}</line>{change}</clef>"


def _group_xml(groups: list[StaffGroup], index: int, numbers: dict[int, int]) -> tuple[list[str], list[str]]:
    """The <part-group> starts before part `index` and stops after it."""
    starts, stops = [], []
    for position, group in enumerate(groups):
        number = numbers.setdefault(position, len(numbers) + 1)
        if group.first == index:
            name = f"<group-name>{_esc(group.name)}</group-name>" if group.name else ""
            starts.append(f'    <part-group type="start" number="{number}">{name}<group-symbol>{group.symbol}'
                          f"</group-symbol><group-barline>{'yes' if group.barline else 'no'}</group-barline></part-group>")
        if group.last == index:
            stops.append(f'    <part-group type="stop" number="{number}"/>')
    return starts, stops


def write_musicxml(score: Score, tab_staff: str = "both") -> str:
    divisions = _divisions(score)
    lines = ['<?xml version="1.0" encoding="UTF-8" standalone="no"?>',
             '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" '
             '"http://www.musicxml.org/dtds/partwise.dtd">',
             '<score-partwise version="4.0">']
    if score.title:
        lines.append(f"  <work><work-title>{_esc(score.title)}</work-title></work>")
    lines.append("  <identification>")
    if score.composer:
        lines.append(f'    <creator type="composer">{_esc(score.composer)}</creator>')
    lines.append("    <encoding><software>CarlEgid</software></encoding>\n  </identification>")
    lines.append("  <part-list>")
    groups = [g for g in score.groups if 0 <= g.first <= g.last < len(score.parts)]
    group_numbers: dict[int, int] = {}
    for number, part in enumerate(score.parts, 1):
        pid = f"P{number}"
        starts, stops = _group_xml(groups, number - 1, group_numbers)
        lines += starts
        lines.append(f'    <score-part id="{pid}">\n      <part-name>{_esc(part.name)}</part-name>')
        if part.drums:
            for pitch in sorted({p for n in part.notes for p in n.pitches}):
                from engine.formats.midi.theory import drum_name
                lines.append(f'      <score-instrument id="{pid}-I{pitch + 1}"><instrument-name>{_esc(drum_name(pitch))}'
                             "</instrument-name></score-instrument>")
            for pitch in sorted({p for n in part.notes for p in n.pitches}):
                lines.append(f'      <midi-instrument id="{pid}-I{pitch + 1}"><midi-channel>10</midi-channel>'
                             f"<midi-unpitched>{pitch + 1}</midi-unpitched></midi-instrument>")
        else:
            name = part.instrument or part.name
            lines.append(f'      <score-instrument id="{pid}-I1"><instrument-name>{_esc(name)}</instrument-name>'
                         "</score-instrument>")
            channel = min(16, number + (1 if number >= 10 else 0))
            lines.append(f'      <midi-instrument id="{pid}-I1"><midi-channel>{channel}</midi-channel>'
                         f"<midi-program>{part.program + 1}</midi-program></midi-instrument>")
        lines.append("    </score-part>")
        lines += stops
    lines.append("  </part-list>")
    for number, part in enumerate(score.parts, 1):
        lines.append(f'  <part id="P{number}">')
        lines += _part_measures(score, part, f"P{number}", divisions, conductor=number == 1, tab_staff=tab_staff)
        lines.append("  </part>")
    lines.append("</score-partwise>")
    return "\n".join(lines) + "\n"


def _tab_attributes(part: Part, clef: tuple[str, int], tab_only: bool = False) -> list[str]:
    """<staves>, the two clefs and the TAB staff's details of a fretted part (first measure); or the TAB staff alone."""
    sign, line = clef
    if tab_only:
        out = ['<clef><sign>TAB</sign><line>5</line></clef>']
    else:
        out = ["<staves>2</staves>",
               f'<clef number="1"><sign>{sign}</sign><line>{line}</line><clef-octave-change>-1</clef-octave-change></clef>',
               '<clef number="2"><sign>TAB</sign><line>5</line></clef>']
    tuning = "".join(
        f'<staff-tuning line="{line_number}"><tuning-step>{step}</tuning-step>'
        + (f"<tuning-alter>{alter}</tuning-alter>" if alter else "") + f"<tuning-octave>{octave}</tuning-octave></staff-tuning>"
        for line_number, (step, alter, octave) in enumerate((spell(p) for p in part.tuning), 1))
    capo = f"<capo>{part.capo}</capo>" if part.capo else ""
    number = "" if tab_only else ' number="2"'
    out.append(f'<staff-details{number}><staff-lines>{len(part.tuning)}</staff-lines>{tuning}{capo}</staff-details>')
    return out


def _staff_streams(score: Score, part: Part, tab_staff: str) -> tuple[list[tuple[int, int, Part, list]], list[str]]:
    """
    The staves of a part as (staff number, voice offset, the part of that staff, its events per measure), and the
    clef / staff attributes of the first measure. Staff 0 = a single staff (no <staff> elements), -1 = a single TAB
    staff; a fretted part repeats its notes on the TAB staff 2 in voices 5-8, a grand staff puts each note on its
    staff (the lower one in voices 5-8).
    """
    fretted = bool(part.tuning) and not part.drums
    if fretted:
        events = measure_events(score, part)
        if tab_staff == "tab":
            return [(-1, 0, part, events)], _tab_attributes(part, _clef(part), True)
        return [(1, 0, part, events), (2, 4, part, events)], _tab_attributes(part, _clef(part))
    if part.staves >= 2 and not part.drums:
        upper, lower = staff_parts(part)
        return ([(1, 0, upper, measure_events(score, upper)), (2, 4, lower, measure_events(score, lower))],
                ["<staves>2</staves>", _clef_xml("treble", 1), _clef_xml("bass", 2)])
    return [(0, 0, part, measure_events(score, part))], [_clef_xml(clef_name(part))]


def _part_measures(score: Score, part: Part, pid: str, divisions: int, conductor: bool, tab_staff: str = "both") -> list[str]:
    out: list[str] = []
    fifths = 0
    previous: Measure | None = None
    streams, staff_attributes = _staff_streams(score, part, tab_staff)
    fretted = bool(part.tuning) and not part.drums
    chords = sorted(part.chords, key=lambda c: c.start)
    chord_starts = [c.start for c in chords]
    for index, measure in enumerate(score.measures):
        implicit = ' implicit="yes"' if index == 0 and measure.length < measure.nominal else ""
        out.append(f'    <measure number="{_esc(measure.number)}"{implicit}>')
        if measure.repeat_start or (measure.endings and (previous is None or previous.endings != measure.endings)):
            out.append('      <barline location="left">')
            if measure.endings and (previous is None or previous.endings != measure.endings):
                numbers = ", ".join(str(n) for n in measure.endings)
                out.append(f'        <ending number="{numbers}" type="start">{numbers}.</ending>')
            if measure.repeat_start:
                out.append('        <repeat direction="forward"/>')
            out.append("      </barline>")
        attributes = []
        if index == 0:
            attributes.append(f"<divisions>{divisions}</divisions>")
        key = measure.key or (0, False)
        if index == 0 or (previous and (previous.key or (0, False)) != key):
            fifths = key[0]
            attributes.append(f"<key><fifths>{key[0]}</fifths><mode>{'minor' if key[1] else 'major'}</mode></key>")
        if index == 0 or (previous and previous.time != measure.time):
            attributes.append(f"<time><beats>{measure.time[0]}</beats><beat-type>{measure.time[1]}</beat-type></time>")
        if index == 0:
            attributes += staff_attributes
        if attributes:
            out.append("      <attributes>" + "".join(attributes) + "</attributes>")
        if conductor:
            for offset, bpm in measure.tempos:
                shift = f"<offset>{int(offset * divisions)}</offset>" if offset else ""
                out.append(f'      <direction placement="above"><direction-type><metronome><beat-unit>quarter</beat-unit>'
                           f"<per-minute>{bpm_text(bpm)}</per-minute></metronome></direction-type>{shift}"
                           f'<sound tempo="{bpm_text(bpm)}"/></direction>')
        low = bisect.bisect_left(chord_starts, measure.start)          # the chords of the measure (the last one
        high = (len(chords) if index == len(score.measures) - 1       # takes those after the end too)
                else bisect.bisect_left(chord_starts, measure.start + measure.length))
        measure_chords = chords[low:high]
        first_voice = True
        for staff, voice_offset, staff_part, events_by_measure in streams:
            for voice, events in events_by_measure[index].items():
                if not first_voice:
                    out.append(f"      <backup><duration>{int(measure.length * divisions)}</duration></backup>")
                for event in events:
                    if first_voice:
                        # the chord symbols go before the event of the first voice they fall on
                        end = event.offset + event.duration
                        while measure_chords and (measure_chords[0].start - measure.start < end or event is events[-1]):
                            symbol = measure_chords.pop(0)
                            shift = max(Fraction(0), symbol.start - measure.start - event.offset)
                            harmony = _harmony_xml(symbol.text, int(shift * divisions))
                            if harmony:
                                out.append(harmony)
                    out += _event_xml(event, voice + voice_offset, divisions, fifths, staff_part, pid, staff,
                                      lyrics=not (fretted and staff == 2))
                first_voice = False
        next_measure = score.measures[index + 1] if index + 1 < len(score.measures) else None
        ending_stops = measure.endings and (next_measure is None or next_measure.endings != measure.endings)
        if measure.repeat_end or ending_stops or next_measure is None:
            out.append('      <barline location="right">')
            if next_measure is None and not measure.repeat_end:
                out.append("        <bar-style>light-heavy</bar-style>")
            if ending_stops:
                numbers = ", ".join(str(n) for n in measure.endings)
                kind = "stop" if measure.repeat_end else "discontinue"
                out.append(f'        <ending number="{numbers}" type="{kind}"/>')
            if measure.repeat_end:
                times = f' times="{measure.repeat_end}"' if measure.repeat_end > 2 else ""
                out.append(f'        <repeat direction="backward"{times}/>')
            out.append("      </barline>")
        out.append("    </measure>")
        previous = measure
    return out


def _harmony_xml(text: str, offset: int) -> str:
    """A chord symbol as <harmony> (root, kind with the written suffix as its text, bass), <offset> in divisions."""
    from engine.formats.musician_files.chords import parse_chord

    shift = f"<offset>{offset}</offset>" if offset > 0 else ""
    chord = parse_chord(text)
    if chord is None:
        if text.strip().upper().replace(".", "") in ("NC", "N/C"):
            return f'      <harmony><root><root-step>C</root-step></root><kind text="N.C.">none</kind>{shift}</harmony>'
        return ""
    kind = KIND_OF_SUFFIX.get(chord.suffix, "other" if chord.suffix else "major")
    bass = ""
    if chord.bass_text:
        step, alter = _step_alter(chord.bass_text)
        bass = f"<bass><bass-step>{step}</bass-step>" + (f"<bass-alter>{alter}</bass-alter>" if alter else "") + "</bass>"
    step, alter = _step_alter(chord.root_text)
    return (f"      <harmony><root><root-step>{step}</root-step>" + (f"<root-alter>{alter}</root-alter>" if alter else "")
            + f'</root><kind text="{_esc(chord.suffix)}">{kind}</kind>{bass}{shift}</harmony>')


def _step_alter(name: str) -> tuple[str, int]:
    step = name[:1].upper()
    rest = name[1:]
    return step, rest.count("#") - rest.count("b")


def _lyric_xml(verses) -> str:
    out = []
    for number, syllable in enumerate(verses, 1):
        if syllable is None or not syllable.text:
            continue
        pieces = syllable.text.split(ELISION)
        body = "".join((f"<elision>{ELISION}</elision>" if i else "") + f"<text>{_esc(piece)}</text>"
                       for i, piece in enumerate(pieces))
        extend = "<extend/>" if syllable.extend else ""
        out.append(f'<lyric number="{number}"><syllabic>{syllable.syllabic}</syllabic>{body}{extend}</lyric>')
    return "".join(out)


def _event_xml(event: Event, voice: int, divisions: int, fifths: int, part: Part, pid: str, staff: int = 0,
               lyrics: bool = True) -> list[str]:
    out: list[str] = []
    staff_xml = f"<staff>{staff}</staff>" if staff > 0 else ""
    frets = {pitch: (string, fret) for pitch, string, fret in event.frets} if staff in (2, -1) and part.tuning else {}
    pieces = [event.duration] if event.whole_measure else split_duration(event.duration)
    for piece_number, piece in enumerate(pieces):
        first, last = piece_number == 0, piece_number == len(pieces) - 1
        shape = None if event.whole_measure else notation_of(piece)
        duration = int(piece * divisions)
        if not event.pitches:
            body = '<rest measure="yes"/>' if event.whole_measure else "<rest/>"
            out.append(f"      <note>{body}<duration>{duration}</duration><voice>{voice}</voice>"
                       + (_shape_xml(shape) if shape else "") + staff_xml + "</note>")
            continue
        for chord_number, pitch in enumerate(event.pitches):
            stop = pitch in event.tie_stop if first else True
            start = pitch in event.tie_start if last else True
            parts = ["<note>"]
            if chord_number:
                parts.append("<chord/>")
            step, alter, octave = spell(pitch, fifths)
            if part.drums:
                parts.append(f"<unpitched><display-step>{step}</display-step><display-octave>{octave}</display-octave></unpitched>")
            else:
                parts.append(f"<pitch><step>{step}</step>" + (f"<alter>{alter}</alter>" if alter else "")
                             + f"<octave>{octave}</octave></pitch>")
            parts.append(f"<duration>{duration}</duration>")
            if stop:
                parts.append('<tie type="stop"/>')
            if start:
                parts.append('<tie type="start"/>')
            if part.drums:
                parts.append(f'<instrument id="{pid}-I{pitch + 1}"/>')
            parts.append(f"<voice>{voice}</voice>")
            if shape:
                parts.append(_shape_xml(shape))
            parts.append(staff_xml)
            technical = (f"<technical><string>{frets[pitch][0]}</string><fret>{frets[pitch][1]}</fret></technical>"
                         if pitch in frets else "")
            if stop or start or technical:
                parts.append("<notations>" + ('<tied type="stop"/>' if stop else "")
                             + ('<tied type="start"/>' if start else "") + technical + "</notations>")
            if first and chord_number == 0 and lyrics:
                if event.verses:
                    parts.append(_lyric_xml(event.verses))
                elif event.lyric:
                    parts.append(_lyric_xml((Syllable(event.lyric[:-1], "begin") if event.lyric.endswith("-")
                                             and len(event.lyric) > 1 else Syllable(event.lyric),)))
            parts.append("</note>")
            out.append("      " + "".join(parts))
    return out


def _shape_xml(shape: tuple[str, int, tuple[int, int] | None]) -> str:
    name, dots, ratio = shape
    text = f"<type>{name}</type>" + "<dot/>" * dots
    if ratio:
        text += (f"<time-modification><actual-notes>{ratio[0]}</actual-notes><normal-notes>{ratio[1]}</normal-notes>"
                 "</time-modification>")
    return text
