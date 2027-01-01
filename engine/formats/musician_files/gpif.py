"""
Guitar Pro 6 (.gpx) and Guitar Pro 7 / 8 (.gp): the score is a GPIF XML document ("score.gpif") in a container.

Containers:
  - .gp (GP7+): a zip; the score is Content/score.gpif (read through SafeZip: the archive limits of the safe
    extractor, byte caps per member);
  - .gpx (GP6): "BCFS" = a small file system of 4096-byte sectors (a directory entry of type 2 holds the file name
    at +4, its size at +0x8C and the list of its data sectors from +0x94, ended by 0; sector 0 is unused); "BCFZ" = the same file system
    compressed: a 32-bit length, then a bit stream (most significant bit first) where 1 + a 4-bit word size + an
    offset and a length (both of that size, least significant bit first) copies bytes already written, and
    0 + a 2-bit count (least significant bit first) is followed by that many literal bytes. The output is bounded.
    A .gpx that starts with "<?xml" or "<gpx" is a GPS track (engine/formats/geodata), not a Guitar Pro file.

GPIF: Score (title, artist, album, words, music, copyright, tabber), MasterTrack (tempo automations: bar, position
in the bar, "120 2" = bpm and the unit), Tracks (name, tuning "Pitches" of the strings lowest first, capo, MIDI
program from GeneralMidi / Sounds, drums from the instrument set or channel 10), MasterBars (time, key, repeats,
alternate endings, sections, and the bar of each track), Bars -> Voices -> Beats -> Notes, Rhythms (note value,
dots, tuplets). A note's pitch: its MIDI number when given, else its string + fret on the track's tuning + capo,
else its written step / octave; ties continue the previous note of the same pitch.

Untrusted input: XML through format_safety.safe_xml (entity declarations refused), sizes and counts bounded.
"""

from __future__ import annotations

import struct
from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree

from engine.formats.musician_files.tabfile import TabError, TabFile, beats_of
from engine.formats.notation.model import Note, Part, ScoreBuilder

SECTOR = 0x1000
MAX_EXPANDED = 64 * 1024 * 1024
MAX_GPIF_BYTES = 64 * 1024 * 1024
NOTE_VALUES = {"Whole": 1, "Half": 2, "Quarter": 4, "Eighth": 8, "16th": 16, "32nd": 32, "64th": 64, "128th": 128,
               "256th": 256, "DoubleWhole": 0}
STEPS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
ACCIDENTALS = {"": 0, "#": 1, "b": -1, "##": 2, "bb": -2, "x": 2, "Sharp": 1, "Flat": -1}


# ---------------------------------------------------------------------------
# Containers
# ---------------------------------------------------------------------------

class _Bits:
    def __init__(self, data: bytes, start: int = 0):
        self.data = data
        self.byte = start
        self.bit = 0

    def read_bit(self) -> int:
        if self.byte >= len(self.data):
            raise EOFError
        value = (self.data[self.byte] >> (7 - self.bit)) & 1
        self.bit += 1
        if self.bit == 8:
            self.bit = 0
            self.byte += 1
        return value

    def bits(self, count: int) -> int:
        value = 0
        for _ in range(count):
            value = (value << 1) | self.read_bit()
        return value

    def bits_reversed(self, count: int) -> int:
        value = 0
        for index in range(count):
            value |= self.read_bit() << index
        return value


def bcfz_decompress(data: bytes, max_bytes: int = MAX_EXPANDED) -> bytes:
    """The BCFS bytes of a BCFZ stream (data after the "BCFZ" header)."""
    if len(data) < 4:
        raise TabError("the .gpx file ends early")
    expected = struct.unpack("<i", data[:4])[0]
    if not 0 < expected <= max_bytes:
        raise TabError(f"implausible .gpx size ({expected:,} bytes, limit {max_bytes:,})")
    out = bytearray()
    reader = _Bits(data, 4)
    try:
        while len(out) < expected:
            if reader.bits(1):
                size = reader.bits(4)
                offset = reader.bits_reversed(size)
                length = reader.bits_reversed(size)
                start = len(out) - offset
                if offset <= 0 or start < 0:
                    raise TabError("damaged .gpx compression (a copy before the start)")
                out += out[start:start + min(offset, length)]
            else:
                for _ in range(reader.bits_reversed(2)):
                    out.append(reader.bits(8))
    except EOFError:
        pass
    return bytes(out[:expected])


def bcfs_files(data: bytes, max_files: int = 64) -> dict[str, bytes]:
    """
    {name: bytes} of a BCFS file system (data after the "BCFS" header). Sectors are visited in order from the
    second; a sector already used as a file's data is never taken for a directory entry (Guitar Pro writes each
    entry before its data sectors, other writers put the entries first: both are read).
    """
    files: dict[str, bytes] = {}
    claimed: set[int] = set()
    sectors = len(data) // SECTOR
    for index in range(1, sectors + 1):
        offset = index * SECTOR
        if index in claimed or offset + 4 > len(data) or len(files) >= max_files:
            continue
        if struct.unpack_from("<i", data, offset)[0] != 2:
            continue
        name = data[offset + 4:offset + 4 + 127].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        size = struct.unpack_from("<i", data, offset + 0x8C)[0] if offset + 0x90 <= len(data) else 0
        if not 0 <= size <= MAX_EXPANDED:
            raise TabError(f"implausible size of {name} in the .gpx file")
        chunks = bytearray()
        pointer = offset + 0x94
        while pointer + 4 <= min(len(data), offset + SECTOR) and len(chunks) < size:
            sector = struct.unpack_from("<i", data, pointer)[0]
            if sector <= 0 or sector * SECTOR >= len(data):
                break
            claimed.add(sector)
            chunks += data[sector * SECTOR:(sector + 1) * SECTOR]
            pointer += 4
        files[name] = bytes(chunks[:size])
    return files


def is_gpx_bytes(head: bytes) -> bool:
    return head[:4] in (b"BCFZ", b"BCFS")


def gpif_from_gpx(data: bytes) -> bytes:
    if data[:4] == b"BCFZ":
        data = bcfz_decompress(data[4:])
        if data[:4] != b"BCFS":
            raise TabError("damaged .gpx file (the expanded data is not a BCFS file system)")
    if data[:4] != b"BCFS":
        raise TabError("not a Guitar Pro 6 file (no BCFZ / BCFS header)")
    files = bcfs_files(data[4:])
    for name, content in files.items():
        if name.lower().endswith("score.gpif"):
            return content
    raise TabError("the .gpx file holds no score.gpif (files: " + ", ".join(sorted(files)[:10]) + ")")


def gpif_from_gp7(path: Path) -> bytes:
    from engine.formats.common.safety import SafeZip

    with SafeZip(path) as archive:
        name = archive.find("Content/score.gpif")
        if name is None:
            raise TabError("the .gp file holds no Content/score.gpif (not a Guitar Pro 7 / 8 file)")
        return archive.read(name, MAX_GPIF_BYTES)


# ---------------------------------------------------------------------------
# GPIF
# ---------------------------------------------------------------------------

def _text(element: ElementTree.Element | None, path: str = "", default: str = "") -> str:
    if element is None:
        return default
    found = element.find(path) if path else element
    return (found.text or "").strip() if found is not None and found.text else default


def _ints(text: str) -> list[int]:
    out = []
    for word in (text or "").split():
        try:
            out.append(int(word))
        except ValueError:
            pass
    return out


def _property(element: ElementTree.Element | None, name: str) -> ElementTree.Element | None:
    if element is None:
        return None
    for prop in element.iter("Property"):
        if prop.get("name") == name:
            return prop
    return None


def _by_id(root: ElementTree.Element, group: str, item: str) -> dict[str, ElementTree.Element]:
    container = root.find(group)
    return {element.get("id", ""): element for element in (container.findall(item) if container is not None else [])}


def read_gpif(data: bytes, format_name: str, max_notes: int = 200_000) -> TabFile:
    from engine.formats.common.safety import safe_xml
    from engine.formats.midi.theory import program_name

    try:
        root = safe_xml(data)
    except ElementTree.ParseError as exc:
        raise TabError(f"score.gpif is not well-formed XML: {exc}") from exc
    if root.tag != "GPIF":
        raise TabError(f"score.gpif has no GPIF root (found <{root.tag}>)")
    builder = ScoreBuilder(format_name, max_notes)
    score_element = root.find("Score")
    info = {}
    for tag, key in (("SubTitle", "subtitle"), ("Artist", "artist"), ("Album", "album"), ("Words", "words"),
                     ("Music", "music"), ("Copyright", "copyright"), ("Tabber", "tab"), ("Instructions", "instructions")):
        value = _text(score_element, tag)
        if value:
            info[key] = value[:300]
    tracks = root.find("Tracks")
    track_elements = tracks.findall("Track") if tracks is not None else []
    if not track_elements:
        raise TabError("the GPIF score has no tracks")
    parts: list[dict] = []
    for number, track in enumerate(track_elements):
        name = _text(track, "Name") or f"Track {number + 1}"
        tuning = _ints(_text(_property(track, "Tuning"), "Pitches"))
        capo_element = _property(track, "CapoFret")
        capo = _ints(_text(capo_element, "Fret"))[0] if capo_element is not None and _ints(_text(capo_element, "Fret")) else 0
        program_text = _text(track, "GeneralMidi/Program") or _text(track, "Sounds/Sound/MIDI/Program")
        program = max(0, min(127, _ints(program_text)[0])) if _ints(program_text) else 0
        channel_text = _text(track, "GeneralMidi/PrimaryChannel") or _text(track, "MidiConnection/PrimaryChannel")
        instrument_set = (_text(track, "InstrumentSet/Type") + " " + (track.find("Instrument").get("ref", "")
                                                                       if track.find("Instrument") is not None else "")).lower()
        drums = "drum" in instrument_set or (_ints(channel_text)[:1] == [9]) or "drmkt" in instrument_set
        valid_tuning = tuple(p for p in tuning if 0 <= p <= 127)[:10] if not drums else ()
        part = Part(name[:80], program, drums, instrument="Drums" if drums else program_name(program),
                    tuning=valid_tuning, capo=max(0, min(24, capo)) if valid_tuning else 0)
        parts.append({"index": builder.add_part(part), "tuning": valid_tuning, "capo": part.capo, "drums": drums})
    bars = _by_id(root, "Bars", "Bar")
    voices = _by_id(root, "Voices", "Voice")
    beats = _by_id(root, "Beats", "Beat")
    notes = _by_id(root, "Notes", "Note")
    rhythms = _by_id(root, "Rhythms", "Rhythm")
    markers: list[tuple[str, str]] = []
    master_bars = root.findall("MasterBars/MasterBar")
    if not master_bars:
        raise TabError("the GPIF score has no measures")
    for index, master in enumerate(master_bars):
        measure = builder.measure(index)
        time = _text(master, "Time")
        if "/" in time:
            top, _, bottom = time.partition("/")
            if top.strip().isdigit() and bottom.strip().isdigit() and 1 <= int(top) <= 64 and int(bottom) in (1, 2, 4, 8, 16, 32, 64):
                measure.time = (int(top), int(bottom))
        accidentals = _ints(_text(master, "Key/AccidentalCount"))
        if accidentals:
            measure.key = (max(-7, min(7, accidentals[0])), _text(master, "Key/Mode").lower() == "minor")
        repeat = master.find("Repeat")
        if repeat is not None:
            measure.repeat_start = repeat.get("start") == "true"
            if repeat.get("end") == "true":
                measure.repeat_end = max(2, _ints(repeat.get("count", "2"))[0] if _ints(repeat.get("count", "2")) else 2)
        endings = tuple(n for n in _ints(_text(master, "AlternateEndings")) if 1 <= n <= 8)
        measure.endings = endings
        section = _text(master, "Section/Text") or _text(master, "Section/Letter")
        if section:
            markers.append((str(index + 1), section[:120]))
        bar_ids = _text(master, "Bars").split()
        for track_number, bar_id in enumerate(bar_ids[:len(parts)]):
            _read_bar(builder, parts[track_number], index, bars.get(bar_id), voices, beats, notes, rhythms)
    for automation in root.findall("MasterTrack/Automations/Automation"):
        if _text(automation, "Type") != "Tempo":
            continue
        bar = _ints(_text(automation, "Bar"))
        value = _text(automation, "Value").split()
        if not bar or not value or not 0 <= bar[0] < len(builder.score.measures):
            continue
        try:
            bpm = float(value[0])
        except ValueError:
            continue
        unit = _ints(value[1])[0] if len(value) > 1 and _ints(value[1]) else 2
        bpm *= {1: 0.5, 2: 1.0, 3: 1.5, 4: 2.0, 5: 3.0}.get(unit, 1.0)    # eighth, quarter, dotted quarter, half, dotted half
        position = _text(automation, "Position")
        try:
            fraction = max(0.0, min(1.0, float(position))) if position else 0.0
        except ValueError:
            fraction = 0.0
        measure = builder.measure(bar[0])
        if 10 <= bpm <= 1000:
            offset = Fraction(fraction).limit_denominator(64) * measure.nominal
            measure.tempos = [t for t in measure.tempos if t[0] != offset] + [(offset, bpm)]
    score = builder.finish()
    score.title = _text(score_element, "Title")[:200]
    score.composer = (info.get("music") or info.get("words") or "")[:120]
    for measure in score.measures:
        measure.tempos.sort()
    return TabFile(score, format_name, "", info, markers)


def _duration(rhythm: ElementTree.Element | None) -> Fraction:
    if rhythm is None:
        return Fraction(1)
    value = NOTE_VALUES.get(_text(rhythm, "NoteValue"), 4)
    beats = Fraction(8) if value == 0 else beats_of(value)
    dots = rhythm.find("AugmentationDot")
    if dots is not None:
        count = _ints(dots.get("count", "1"))[0] if _ints(dots.get("count", "1")) else 1
        beats *= Fraction(3, 2) if count == 1 else Fraction(7, 4) if count == 2 else Fraction(1)
    tuplet = rhythm.find("PrimaryTuplet")
    if tuplet is not None:
        actual, normal = _ints(tuplet.get("num", "1"))[:1] or [1], _ints(tuplet.get("den", "1"))[:1] or [1]
        if actual[0] > 0 and normal[0] > 0:
            beats *= Fraction(normal[0], actual[0])
    return beats


def _pitch(note: ElementTree.Element, part: dict) -> tuple[int, int, int] | None:
    """(pitch, MusicXML string number, fret) or (pitch, 0, 0) without a string."""
    midi = _ints(_text(_property(note, "Midi"), "Number"))
    string = _ints(_text(_property(note, "String"), "String"))
    fret = _ints(_text(_property(note, "Fret"), "Fret"))
    tuning = part["tuning"]
    if string and fret and tuning and 0 <= string[0] < len(tuning):
        pitch = tuning[string[0]] + part["capo"] + fret[0]
        return (midi[0] if midi else pitch), len(tuning) - string[0], fret[0]
    if midi:
        return midi[0], 0, 0
    for name in ("ConcertPitch", "TransposedPitch"):
        prop = _property(note, name)
        if prop is not None:
            step = _text(prop, "Pitch/Step")
            octave = _ints(_text(prop, "Pitch/Octave"))
            if step in STEPS and octave:
                return (octave[0] + 1) * 12 + STEPS[step] + ACCIDENTALS.get(_text(prop, "Pitch/Accidental"), 0), 0, 0
    tone = _ints(_text(_property(note, "Tone"), "Step"))
    octave = _ints(_text(_property(note, "Octave"), "Number"))
    if tone and octave:
        return (octave[0] + 1) * 12 + tone[0], 0, 0
    element = _ints(_text(_property(note, "Element"), "Element"))
    if part["drums"] and element:
        return {0: 36, 1: 38, 2: 42, 3: 46, 4: 49, 5: 51, 6: 45, 7: 48, 8: 50}.get(element[0], 38), 0, 0
    return None


def _read_bar(builder: ScoreBuilder, part: dict, measure: int, bar: ElementTree.Element | None, voices: dict,
              beats: dict, notes: dict, rhythms: dict) -> None:
    if bar is None:
        return
    last = part.setdefault("last", {})
    for voice_number, voice_id in enumerate(_text(bar, "Voices").split()[:4], 1):
        voice = voices.get(voice_id)
        if voice is None:
            continue
        offset = Fraction(0)
        for beat_id in _text(voice, "Beats").split()[:1024]:
            beat = beats.get(beat_id)
            if beat is None:
                continue
            rhythm = beat.find("Rhythm")
            duration = _duration(rhythms.get(rhythm.get("ref", "")) if rhythm is not None else None)
            builder.reach(measure, offset + duration)
            pitches: list[tuple[int, int, int]] = []
            for note_id in _text(beat, "Notes").split()[:16]:
                note = notes.get(note_id)
                if note is None:
                    continue
                muted = _property(note, "Muted")
                if muted is not None and muted.find("Enable") is not None:
                    continue                                    # dead note
                found = _pitch(note, part)
                if found is None or not 0 <= found[0] <= 127:
                    continue
                tie = note.find("Tie")
                if tie is not None and tie.get("destination") == "true":
                    previous = last.get((voice_number, found[0]))
                    if previous is not None:
                        previous.ties = tuple(sorted(set(previous.ties) | {found[0]}))
                pitches.append(found)
            if pitches:
                velocity = {"PPP": 15, "PP": 31, "P": 47, "MP": 63, "MF": 79, "F": 95, "FF": 111, "FFF": 127}.get(
                    _text(beat, "Dynamic"), 79)
                frets = () if part["drums"] else tuple(p for p in pitches if p[1])
                made = Note(offset, duration, tuple(sorted({p for p, _, _ in pitches})), voice_number,
                            velocity=velocity, frets=frets)
                builder.note(part["index"], measure, offset, made)
                for pitch, _, _ in pitches:
                    last[(voice_number, pitch)] = made
            offset += duration


def read_gpx(path: Path, max_notes: int = 200_000) -> TabFile:
    data = Path(path).read_bytes()
    return read_gpif(gpif_from_gpx(data), "Guitar Pro 6 (.gpx)", max_notes)


def read_gp7(path: Path, max_notes: int = 200_000) -> TabFile:
    return read_gpif(gpif_from_gp7(Path(path)), "Guitar Pro 7 (.gp)", max_notes)
