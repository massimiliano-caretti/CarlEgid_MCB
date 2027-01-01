"""
MuseScore files: .mscx (the score as XML) and .mscz (a zip holding the .mscx, its style, thumbnails, audio), as
written by MuseScore 2, 3 and 4. Reading only: CarlEgid writes MusicXML, which every MuseScore version opens.

Layout of a score: <museScore version="..."><Score> with
  - <Part>: its <Staff id> references, <trackName>, <Instrument> (longName, instrumentId, <Channel><program value>,
    <useDrumset> for drum kits) and the staff type (percussion);
  - one <Staff id="N"> per staff with the measures: <Measure> (attributes len="3/4" for irregular measures; children
    <startRepeat/>, <endRepeat>times</endRepeat>) holding one <voice> per voice (MuseScore 2 puts the elements
    directly in the measure). In a voice: <KeySig> (accidental, or concertKey in MuseScore 4; mode), <TimeSig>
    (sigN / sigD), <Tempo> (tempo in quarter notes per SECOND), <Chord> (durationType, dots, <Note><pitch> = MIDI
    pitch, ties as <Tie> (MS 2/3) or <Spanner type="Tie"> (MS 4), <Lyrics><text>), <Rest> (durationType "measure" =
    the whole measure), <Tuplet> (normalNotes / actualNotes; ended by <endTuplet/>, or referenced by id in MS 2),
    <location><fractions> (moves the position), volta spanners (<Spanner type="Volta"> with endings and a length
    in measures). Grace notes (acciaccatura, appoggiatura, grace4...) take no time and are left out.
  - the title: <metaTag name="workTitle">, or the Title text of the first vertical frame.
A .mscz names its score in META-INF/container.xml (rootfile full-path); otherwise its first .mscx is read.

Untrusted input: the same XML and zip defences as MusicXML (engine/knowledge/format_safety).
"""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree

from engine.formats.notation.model import NotationError, Note, Part, Score, ScoreBuilder, parse_fraction, parse_int
from engine.formats.common.budget import check_size

MAX_FILE_BYTES = 64 * 1024 * 1024
DURATIONS = {"long": Fraction(16), "breve": Fraction(8), "whole": Fraction(4), "half": Fraction(2),
             "quarter": Fraction(1), "eighth": Fraction(1, 2), "16th": Fraction(1, 4), "32nd": Fraction(1, 8),
             "64th": Fraction(1, 16), "128th": Fraction(1, 32), "256th": Fraction(1, 64)}
GRACE_TAGS = ("acciaccatura", "appoggiatura", "grace4", "grace16", "grace32", "grace8after", "grace16after",
              "grace32after")


def _text(element: ElementTree.Element | None, path: str, default: str = "") -> str:
    if element is None:
        return default
    found = element.find(path)
    return (found.text or "").strip() if found is not None and found.text else default


def _int(text: str, default: int = 0) -> int:
    return parse_int(text, default)


def _fraction(text: str) -> Fraction | None:
    return parse_fraction(text)


def mscz_score_bytes(path: Path) -> bytes:
    from engine.formats.common.safety import SafeZip, UnsafeDocument, safe_xml

    try:
        with SafeZip(path, MAX_FILE_BYTES) as archive:
            target = None
            if "META-INF/container.xml" in archive:
                container = safe_xml(archive.read("META-INF/container.xml", 1024 * 1024))
                for element in container.iter():
                    if element.tag.rsplit("}", 1)[-1] == "rootfile" and str(element.get("full-path", "")).lower().endswith(".mscx"):
                        target = element.get("full-path")
                        break
            if target is None or target not in archive:
                target = next((name for name in archive.namelist() if name.lower().endswith(".mscx")), None)
            if target is None:
                raise NotationError("MuseScore .mscz without a .mscx score inside")
            return archive.read(target, MAX_FILE_BYTES)
    except UnsafeDocument as exc:
        raise NotationError(str(exc)) from exc
    except NotationError:
        raise
    except Exception as exc:                     # zipfile.BadZipFile, KeyError, OSError...
        raise NotationError(f"cannot read the .mscz archive: {type(exc).__name__}: {exc}") from exc


def read_musescore(path: Path, max_notes: int = 200_000) -> Score:
    path = Path(path)
    check_size(path, MAX_FILE_BYTES, NotationError, "file too large ({size:,} bytes, limit {limit:,})")
    data = mscz_score_bytes(path) if path.suffix.lower() == ".mscz" else path.read_bytes()
    return parse_musescore(data, max_notes)


def parse_musescore(data: bytes, max_notes: int = 200_000) -> Score:
    from engine.formats.common.safety import UnsafeDocument, safe_xml

    try:
        root = safe_xml(data)
    except UnsafeDocument as exc:
        raise NotationError(str(exc)) from exc
    except ElementTree.ParseError as exc:
        raise NotationError(f"the MuseScore file is not well formed: {exc}") from exc
    if root.tag != "museScore":
        raise NotationError(f"not a MuseScore file (root element <{root.tag}>)")
    score_element = root.find("Score")
    if score_element is None:
        raise NotationError("MuseScore file without a <Score>")
    builder = ScoreBuilder(f"MuseScore {root.get('version', '')}".strip(), max_notes)
    score = builder.score
    for tag in score_element.findall("metaTag"):
        name, value = tag.get("name", ""), (tag.text or "").strip()
        if name == "workTitle" and value:
            score.title = value
        elif name == "composer" and value:
            score.composer = value
    staves = {staff.get("id", ""): staff for staff in score_element.findall("Staff")}
    if not score.title:
        score.title = _frame_title(staves)
    parts = score_element.findall("Part")
    if not parts:
        raise NotationError("MuseScore file without parts")
    first_staff = True
    for number, part_element in enumerate(parts):
        instrument = part_element.find("Instrument")
        name = (_text(part_element, "trackName") or _text(instrument, "longName") or _text(instrument, "trackName")
                or f"Part {number + 1}")
        program = 0
        if instrument is not None:
            channel = instrument.find("Channel/program")
            if channel is not None:
                program = max(0, min(127, _int(channel.get("value", "0"))))
        drums = _text(instrument, "useDrumset") == "1" or any(
            (staff_type.get("group") == "percussion") for staff_type in part_element.iter("StaffType"))
        part = Part(name, program, drums, instrument=_text(instrument, "longName"))
        index = builder.add_part(part)
        for staff_ref in part_element.findall("Staff"):
            staff = staves.get(staff_ref.get("id", ""))
            if staff is None:
                continue
            _read_staff(builder, index, staff, conductor=first_staff)
            first_staff = False
    return builder.finish()


def _frame_title(staves: dict[str, ElementTree.Element]) -> str:
    for staff in staves.values():
        for frame in staff.findall("VBox"):
            for text in frame.findall("Text"):
                if _text(text, "style").lower() == "title":
                    return "".join((text.find("text").itertext() if text.find("text") is not None else [])).strip()
        break
    return ""


def _read_staff(builder: ScoreBuilder, part: int, staff: ElementTree.Element, conductor: bool) -> None:
    volta_left = 0
    volta_numbers: tuple[int, ...] = ()
    for measure_index, measure_element in enumerate(staff.findall("Measure")):
        measure = builder.measure(measure_index)
        length = _fraction(measure_element.get("len", ""))
        voices = measure_element.findall("voice") or [measure_element]
        if conductor:
            if measure_element.find("startRepeat") is not None:
                measure.repeat_start = True
            if measure_element.find("endRepeat") is not None:
                measure.repeat_end = max(2, _int(_text(measure_element, "endRepeat") or "2", 2))
            # time signature first (the measure's nominal length depends on it)
            for voice in voices[:1]:
                for element in voice:
                    if element.tag == "TimeSig":
                        top, bottom = _int(_text(element, "sigN"), 4), _int(_text(element, "sigD"), 4)
                        if 1 <= top <= 64 and bottom in (1, 2, 4, 8, 16, 32, 64):
                            measure.time = (top, bottom)
                    elif element.tag == "KeySig":
                        fifths = _text(element, "concertKey") or _text(element, "accidental") or _text(element, "key")
                        measure.key = (max(-7, min(7, _int(fifths))), _text(element, "mode") == "minor")
        measure_length = length * 4 if length else measure.nominal
        if volta_left > 0 and conductor:
            measure.endings = volta_numbers
            volta_left -= 1
        for voice_number, voice in enumerate(voices, 1):
            position = Fraction(0)
            tuplet: Fraction | None = None
            tuplets_by_id: dict[str, Fraction] = {}
            for element in voice:
                tag = element.tag
                if tag == "Chord":
                    if any(element.find(grace) is not None for grace in GRACE_TAGS):
                        continue
                    duration = _duration(element, measure_length, tuplet, tuplets_by_id)
                    pitches, ties, lyric = [], [], ""
                    for note in element.findall("Note"):
                        pitch = _int(_text(note, "pitch"), -1)
                        if not 0 <= pitch <= 127:
                            continue
                        pitches.append(pitch)
                        if note.find("Tie") is not None or any(s.get("type") == "Tie" and s.find("next") is not None
                                                                for s in note.findall("Spanner")):
                            ties.append(pitch)
                    lyrics = element.find("Lyrics")
                    if lyrics is not None and lyrics.find("text") is not None:
                        lyric = "".join(lyrics.find("text").itertext()).strip()
                        if _text(lyrics, "syllabic") in ("begin", "middle"):
                            lyric += "-"
                    if pitches:
                        builder.note(part, measure_index, position,
                                     Note(position, duration, tuple(sorted(set(pitches))), voice_number, tuple(sorted(set(ties))), lyric))
                    position += duration
                    builder.reach(measure_index, position)
                elif tag == "Rest":
                    position += _duration(element, measure_length, tuplet, tuplets_by_id)
                    builder.reach(measure_index, position)
                elif tag == "Tuplet":
                    normal, actual = _int(_text(element, "normalNotes"), 0), _int(_text(element, "actualNotes"), 0)
                    if normal and actual:
                        ratio = Fraction(normal, actual)
                        if element.get("id"):
                            tuplets_by_id[element.get("id")] = ratio
                        else:
                            tuplet = ratio
                elif tag == "endTuplet":
                    tuplet = None
                elif tag == "location":
                    move = _fraction(_text(element, "fractions"))
                    if move is not None:
                        position = max(Fraction(0), position + move * 4)
                elif tag == "Tempo" and conductor:
                    per_second = _fraction(_text(element, "tempo"))
                    if per_second and 0 < per_second * 60 <= 1000:
                        measure.tempos.append((position, float(per_second * 60)))
                elif tag == "Spanner" and element.get("type") == "Volta" and conductor:
                    volta = element.find("Volta")
                    if volta is not None:
                        numbers = tuple(n for n in (_int(x) for x in _text(volta, "endings").replace(",", " ").split()) if n)
                        span = _int(_text(element, "next/location/measures"), 1) or 1
                        volta_numbers = numbers or (1,)
                        measure.endings = volta_numbers
                        volta_left = max(0, span - 1)
                elif tag == "Volta" and conductor:                  # MuseScore 2: <Volta id> ... <endSpanner>
                    numbers = tuple(n for n in (_int(x) for x in _text(element, "endings").replace(",", " ").split()) if n)
                    volta_numbers = numbers or (1,)
                    measure.endings = volta_numbers
                    volta_left = 1 << 20
                elif tag == "endSpanner" and volta_left > (1 << 19):
                    volta_left = 0
        if length:
            builder.reach(measure_index, measure_length)


def _duration(element: ElementTree.Element, measure_length: Fraction, tuplet: Fraction | None,
              tuplets_by_id: dict[str, Fraction]) -> Fraction:
    kind = _text(element, "durationType", "quarter")
    if kind == "measure":
        given = _fraction(_text(element, "duration"))
        return given * 4 if given else measure_length
    value = DURATIONS.get(kind, Fraction(1))
    dots = max(0, min(4, _int(_text(element, "dots"), 0)))         # a hostile count would make 2 ** dots explode
    value *= 2 - Fraction(1, 2 ** dots)
    reference = _text(element, "Tuplet")
    if reference and reference in tuplets_by_id:
        value *= tuplets_by_id[reference]
    elif tuplet is not None:
        value *= tuplet
    return value
