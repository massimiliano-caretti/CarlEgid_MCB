"""Writing a Score as MEI: score definition, staff groups, layers, accidentals against the key, verses."""

from __future__ import annotations

import bisect
from fractions import Fraction

from engine.formats.notation.layout import CLEFS, Event, clef_name, measure_events, staff_parts
from engine.formats.notation.model import (
    ELISION, XML_FORBIDDEN, Measure, NotationError, Part, Score, bpm_text, key_alterations, notation_of, spell,
    split_duration,
)

from engine.formats.notation.mei.common import ACCIDENTAL_NAMES, MEI_NS, TYPE_DURATIONS, WORDPOS_OF


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def _esc(text: str) -> str:
    """Text for an XML element or attribute: escaped, and without the characters XML 1.0 forbids (control codes a
    title read from another format may carry would make the whole file unreadable)."""
    text = XML_FORBIDDEN.sub("", str(text))
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _key_sig(key: tuple[int, bool] | None) -> str:
    fifths = (key or (0, False))[0]
    return "0" if fifths == 0 else f"{abs(fifths)}{'s' if fifths > 0 else 'f'}"


def _clef_attributes(name: str) -> str:
    sign, line, octave = CLEFS.get(name, CLEFS["treble"])
    shape = "perc" if sign == "percussion" else sign
    text = f'clef.shape="{shape}" clef.line="{line}"'
    if octave:
        text += f' clef.dis="{8 if abs(octave) == 1 else 15}" clef.dis.place="{"below" if octave < 0 else "above"}"'
    return text


def _staff_def(number: int, part: Part, clef: str, label: str, measure: Measure) -> str:
    label_xml = f"<label>{_esc(label)}</label>" if label else ""
    channel = ' midi.channel="9"' if part.drums else ""
    instrument = f'<instrDef midi.instrnum="{part.program}"{channel}/>'
    return (f'<staffDef n="{number}" lines="5" {_clef_attributes(clef)} key.sig="{_key_sig(measure.key)}" '
            f'meter.count="{measure.time[0]}" meter.unit="{measure.time[1]}">{label_xml}{instrument}</staffDef>')


def write_mei(score: Score) -> str:
    if not score.measures:
        raise NotationError("the score has no measures")
    first = score.measures[0]
    # staves: (staff number, part index, the part of that staff)
    staves: list[tuple[int, int, Part]] = []
    for index, whole in enumerate(score.parts):
        for part in staff_parts(whole):
            staves.append((len(staves) + 1, index, part))
    out = ['<?xml version="1.0" encoding="UTF-8"?>', f'<mei xmlns="{MEI_NS}" meiversion="5.0">',
           "  <meiHead>", "    <fileDesc>", "      <titleStmt>",
           f"        <title>{_esc(score.title or 'Untitled')}</title>"]
    if score.composer:
        out.append(f'        <respStmt><persName role="composer">{_esc(score.composer)}</persName></respStmt>')
    out += ["      </titleStmt>", "      <pubStmt><respStmt><name>CarlEgid</name></respStmt></pubStmt>", "    </fileDesc>",
            "  </meiHead>", "  <music><body><mdiv><score>",
            f'    <scoreDef key.sig="{_key_sig(first.key)}" meter.count="{first.time[0]}" meter.unit="{first.time[1]}">']
    out.append("      <staffGrp>")
    out += _staff_groups(score, staves, first)
    out += ["      </staffGrp>", "    </scoreDef>", "    <section>"]
    events = {number: measure_events(score, part) for number, _, part in staves}
    chords = {number: sorted(part.chords, key=lambda c: c.start) for number, _, part in staves}
    chord_starts = {number: [c.start for c in items] for number, items in chords.items()}
    fifths = (first.key or (0, False))[0]
    previous: Measure | None = None
    open_ending: tuple[int, ...] = ()
    for index, measure in enumerate(score.measures):
        if previous is not None and ((previous.key or (0, False)) != (measure.key or (0, False))
                                     or previous.time != measure.time):
            fifths = (measure.key or (0, False))[0]
            out.append(f'      <scoreDef key.sig="{_key_sig(measure.key)}" meter.count="{measure.time[0]}" '
                       f'meter.unit="{measure.time[1]}"/>')
        if measure.endings != open_ending:
            if open_ending:
                out.append("      </ending>")
            if measure.endings:
                numbers = ", ".join(str(n) for n in measure.endings)
                out.append(f'      <ending n="{numbers}" label="{numbers}.">')
            open_ending = measure.endings
        next_measure = score.measures[index + 1] if index + 1 < len(score.measures) else None
        attributes = f' n="{_esc(measure.number)}"'
        if index == 0 and measure.length < measure.nominal:
            attributes += ' type="upbeat" metcon="false"'
        if measure.repeat_start:
            attributes += ' left="rptstart"'
        if measure.repeat_end:
            attributes += ' right="rptend"'
        elif next_measure is None:
            attributes += ' right="end"'
        out.append(f"      <measure{attributes}>")
        for number, part_index, part in staves:
            out.append(f'        <staff n="{number}">')
            for voice, voice_events in events[number][index].items():
                out.append(f'          <layer n="{voice}">')
                out += _layer(voice_events, fifths, part)
                out.append("          </layer>")
            out.append("        </staff>")
        for number, _part_index, _part in staves:
            # the chords of the measure (the last one takes those after the end too), found by bisection
            low = bisect.bisect_left(chord_starts[number], measure.start)
            high = (len(chords[number]) if next_measure is None
                    else bisect.bisect_left(chord_starts[number], measure.start + measure.length))
            for chord in chords[number][low:high]:
                beat = (chord.start - measure.start) * Fraction(measure.time[1], 4) + 1
                out.append(f'        <harm staff="{number}" tstamp="{float(beat):g}">{_esc(chord.text)}</harm>')
        for offset, bpm in measure.tempos:
            beat = offset * Fraction(measure.time[1], 4) + 1
            out.append(f'        <tempo staff="1" tstamp="{float(beat):g}" mm="{bpm_text(round(bpm, 2))}" mm.unit="4" '
                       f'midi.bpm="{bpm_text(round(bpm, 2))}">&#x2669; = {bpm_text(round(bpm))}</tempo>')
        out.append("      </measure>")
        previous = measure
    if open_ending:
        out.append("      </ending>")
    out += ["    </section>", "  </score></mdiv></body></music>", "</mei>"]
    return "\n".join(out) + "\n"


def _staff_groups(score: Score, staves: list[tuple[int, int, Part]], first: Measure) -> list[str]:
    """The staffGrp tree: the score's groups as bracket / brace groups, a two-staff part as a labelled brace."""
    out: list[str] = []
    groups = sorted((g for g in score.groups if 0 <= g.first <= g.last < len(score.parts)),
                    key=lambda g: (g.first, -g.last))
    by_part: dict[int, list[tuple[int, Part]]] = {}
    for number, index, part in staves:
        by_part.setdefault(index, []).append((number, part))
    index = 0
    while index < len(score.parts):
        group = next((g for g in groups if g.first == index and not (g.first == g.last and score.parts[index].staves >= 2)),
                     None)
        members = range(group.first, group.last + 1) if group else range(index, index + 1)
        indent = "        " if group else "      "
        if group:
            label = f"<label>{_esc(group.name)}</label>" if group.name else ""
            out.append(f'      <staffGrp symbol="{group.symbol if group.symbol in ("bracket", "brace", "line") else "bracket"}" '
                       f'bar.thru="{"true" if group.barline else "false"}">{label}')
        for member in members:
            whole = score.parts[member]
            items = by_part.get(member, [])
            if len(items) == 2:
                out.append(f'{indent}<staffGrp symbol="brace" bar.thru="true"><label>{_esc(whole.name)}</label>')
                for number, part in items:
                    out.append(f"{indent}  " + _staff_def(number, whole, clef_name(part), "", first))
                out.append(f"{indent}</staffGrp>")
            else:
                for number, part in items:
                    out.append(indent + _staff_def(number, whole, clef_name(part), whole.name, first))
        if group:
            out.append("      </staffGrp>")
        index = members[-1] + 1
    return out


def _accidental(pitch: int, fifths: int, bar_state: dict, key: dict) -> tuple[str, int, str]:
    """(pname, oct, accidental attributes) of a pitch against the key and the accidentals of the measure."""
    step, alter, octave = spell(pitch, fifths)
    current = bar_state.get((step, octave), key.get(step, 0))
    if alter != current:
        bar_state[(step, octave)] = alter
        return step.lower(), octave, f' accid="{ACCIDENTAL_NAMES[alter]}"'
    if alter:
        return step.lower(), octave, f' accid.ges="{ACCIDENTAL_NAMES[alter]}"'
    return step.lower(), octave, ""


def _verses_xml(verses) -> str:
    out = []
    for number, syllable in enumerate(verses, 1):
        if syllable is None or not syllable.text:
            continue
        pieces = syllable.text.split(ELISION)
        syls = []
        for position, piece in enumerate(pieces):
            last = position == len(pieces) - 1
            wordpos = WORDPOS_OF.get(syllable.syllabic, "")
            attributes = f' wordpos="{wordpos}"' if wordpos and (position == 0 or last) else ""
            con = "b" if not last else ("d" if syllable.hyphen_after else "u" if syllable.extend else "")
            attributes += f' con="{con}"' if con else ""
            syls.append(f"<syl{attributes}>{_esc(piece)}</syl>")
        out.append(f'<verse n="{number}">{"".join(syls)}</verse>')
    return "".join(out)


def _layer(events: list[Event], fifths: int, part: Part) -> list[str]:
    out: list[str] = []
    key = key_alterations(fifths)
    bar_state: dict = {}
    pieces: list[tuple[Event, Fraction, bool, bool, tuple[int, int] | None]] = []
    for event in events:
        parts = [event.duration] if event.whole_measure else split_duration(event.duration)
        for number, piece in enumerate(parts):
            shape = None if event.whole_measure else notation_of(piece)
            pieces.append((event, piece, number == 0, number == len(parts) - 1, shape[2] if shape else None))
    run_left = 0
    for k, (event, piece, first, last, ratio) in enumerate(pieces):
        if ratio and run_left == 0:
            run_left = 1
            while k + run_left < len(pieces) and pieces[k + run_left][4] == ratio:
                run_left += 1
            out.append(f'            <tuplet num="{ratio[0]}" numbase="{ratio[1]}">')
        shape = notation_of(piece)
        if event.whole_measure:
            out.append("            <mRest/>")
        else:
            if shape is None:
                dur, dots = "4", 0                   # cannot happen after split_duration; kept safe
            else:
                dur, dots = TYPE_DURATIONS.get(shape[0], "4"), shape[1]
            timing = f'dur="{dur}"' + (f' dots="{dots}"' if dots else "")
            if not event.pitches:
                out.append(f"            <rest {timing}/>")
            else:
                ties: list[str] = []
                for pitch in event.pitches:
                    stop = pitch in event.tie_stop if first else True
                    start = pitch in event.tie_start if last else True
                    ties.append("m" if stop and start else "i" if start else "t" if stop else "")
                verses = _verses_xml(event.verses) if first and not part.drums else ""
                notes = []
                for number, (pitch, tie) in enumerate(zip(event.pitches, ties)):
                    name, octave, accidental = _accidental(pitch, fifths, bar_state, key)
                    tie_xml = f' tie="{tie}"' if tie else ""
                    own = timing if len(ties) == 1 else ""
                    head = f'<note pname="{name}" oct="{octave}"{accidental}{tie_xml}' + (f" {own}" if own else "")
                    # the lyrics go in the (first) note: every MEI reader looks for them there
                    notes.append(f"{head}>{verses}</note>" if verses and number == 0 else f"{head}/>")
                if len(notes) == 1:
                    out.append(f"            {notes[0]}")
                else:
                    out.append(f"            <chord {timing}>{''.join(notes)}</chord>")
        if ratio:
            run_left -= 1
            if run_left == 0:
                out.append("            </tuplet>")
    return out
