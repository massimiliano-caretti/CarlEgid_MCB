"""
I49 Guitar Pro and tablatures (engine/formats/musician_files: guitarpro, gpif, tab, tabfile; engine/formats/notation's TAB staff):

  - Guitar Pro 3 and 5 binary files (built here byte by byte following the format's layout): tracks, tuning, capo,
    measures with time / repeats / endings / markers, notes from string + fret, ties, dead notes, rests, tempo
    changes of the mix table; truncated or foreign files fail with TabError;
  - Guitar Pro 6 .gpx (a BCFS file system, and BCFZ-compressed with literal runs and back references) and 7 .gp
    (zip) around a GPIF score; a GPS .gpx is not taken for Guitar Pro;
  - ASCII tabs (labels -> tuning, bars, two-digit frets, timing by columns), written back; the JSON tablature;
    frets assigned to a score;
  - MusicXML with a TAB staff (standard + TAB, or TAB only) read back with strings and frets; plain parts unchanged;
  - convert_tablature: MusicXML / MIDI / ASCII tab / PNG; inspect_file / summarize_document; the upload description.
"""

from __future__ import annotations

import asyncio
import struct
import zipfile
from fractions import Fraction
from pathlib import Path

import pytest

from engine.formats.musician_files.tabfile import TabError

# --------------------------------------------------------------------------- #
# Guitar Pro 3 / 5 files built byte by byte
# --------------------------------------------------------------------------- #

I = lambda v: struct.pack("<i", v)                     # noqa: E731
B = lambda v: struct.pack("<b", v)                     # noqa: E731
U = lambda v: bytes([v])                               # noqa: E731


def bss(text: str, size: int) -> bytes:
    raw = text.encode("cp1252")
    return bytes([len(raw)]) + raw.ljust(size, b"\0")[:size]


def ibss(text: str) -> bytes:
    raw = text.encode("cp1252")
    return I(len(raw) + 1) + bytes([len(raw)]) + raw


def note(fret: int, kind: int = 1, gp5: bool = True) -> bytes:
    return U(0x20) + U(kind) + B(fret) + (U(0) if gp5 else b"")


def beat(notes: dict[int, bytes], value: int = 0, gp5: bool = True, status: int | None = None, mix_tempo: int | None = None,
         dotted: bool = False) -> bytes:
    flags = (0x40 if status is not None else 0) | (0x10 if mix_tempo is not None else 0) | (0x01 if dotted else 0)
    out = U(flags) + (U(status) if status is not None else b"") + B(value)
    if mix_tempo is not None:
        out += B(-1)
        if gp5:
            out += b"\0" * 16                          # RSE instrument (5.10)
        out += B(-1) * 6
        if gp5:
            out += ibss("")                            # tempo name
        out += I(mix_tempo) + B(0)                     # tempo, its duration
        if gp5:
            out += U(0)                                # hide tempo
            out += B(0) + B(0) + ibss("") + ibss("")   # flags, wah, RSE effect
    mask = 0
    for string in notes:
        mask |= 1 << (7 - string)
    out += U(mask)
    for string in sorted(notes):
        out += notes[string]
    if gp5:
        out += struct.pack("<h", 0)
    return out


def gp5_file(capo: int = 0) -> bytes:
    out = bss("FICHIER GUITAR PRO v5.10", 30)
    out += b"".join(ibss(t) for t in ("Riff", "", "The Band", "Album", "", "Composer", "", "Tabber", "")) + I(0)
    out += I(0) + b"".join(I(1) + I(0) for _ in range(5))                   # lyrics
    out += I(0) + I(0) + b"\0" * 11                                          # RSE master effect
    out += b"\0" * (8 + 16 + 4 + 2) + b"".join(ibss("") for _ in range(10))  # page setup
    out += ibss("Moderate") + I(100) + U(0) + B(0) + I(0)                    # tempo name, tempo, hide, key, octave
    for channel in range(64):
        out += I(29 if channel == 0 else 0) + b"\0" * 8
    out += b"\0" * 38 + I(0)                                                 # directions, master reverb
    out += I(2) + I(2)                                                       # measures, tracks
    # measure 1: 4/4, repeat start, marker "Intro"; measure 2: repeat end (x2), alternative ending 1
    out += U(0x01 | 0x02 | 0x04 | 0x20) + B(4) + B(4) + ibss("Intro") + b"\0" * 4 + b"\0" * 4 + U(0) + U(0)
    out += U(0) + U(0x08 | 0x10) + B(2) + U(1) + U(0)
    for number, (name, flags, tuning, channel) in enumerate((("Lead", 0, [64, 59, 55, 50, 45, 40], 1),
                                                             ("Drums", 1, [0, 0, 0, 0, 0, 0], 10))):
        if number == 0:
            out += U(0)
        out += U(flags) + bss(name, 40) + I(6) + b"".join(I(p) for p in tuning) + I(-1)
        out += I(1) + I(channel) + I(channel) + I(24) + I(capo if number == 0 else 0) + b"\0" * 4
        out += b"\0" * (2 + 1 + 1 + 1 + 12 + 12) + b"\0" * 16 + b"\0" * 4 + ibss("") + ibss("")
    out += U(0)
    # measure 1, lead: E4 open (string 1) quarter, chord G3+B3 (strings 3+2 frets 0,0) quarter, D3 (string 4
    # fret 0) quarter tied to an eighth, a dead note (eighth)
    lead1 = I(5) + beat({1: note(0)}) + beat({3: note(0), 2: note(0)}) + beat({4: note(0)}) + \
        beat({4: note(0, kind=2)}, value=1) + beat({5: note(3, kind=3)}, value=1)
    drums1 = I(2) + beat({1: note(36)}, value=-1) + beat({1: note(38)}, value=-1)
    # measure 2, lead: C4 (string 2 fret 1) half with a tempo change to 140, then a half rest
    lead2 = I(2) + beat({2: note(1)}, value=-1, mix_tempo=140) + beat({}, value=-1, status=2)
    drums2 = I(1) + beat({1: note(42)}, value=-2)
    for lead, drums in ((lead1, drums1), (lead2, drums2)):
        out += lead + I(0) + U(0)                                           # voice 1, empty voice 2, line break
        out += drums + I(0) + U(0)
    return out


def gp3_file() -> bytes:
    out = bss("FICHIER GUITAR PRO v3.00", 30)
    out += b"".join(ibss(t) for t in ("Old song", "", "Artist", "", "", "", "", "")) + I(0)
    out += U(0) + I(90) + I(1)                                              # triplet feel, tempo, key (G)
    for channel in range(64):
        out += I(33) + b"\0" * 8
    out += I(1) + I(1)
    out += U(0x01 | 0x02) + B(3) + B(4)
    out += U(0) + bss("Bass", 40) + I(4) + b"".join(I(p) for p in [43, 38, 33, 28, 0, 0, 0])
    out += I(1) + I(1) + I(2) + I(24) + I(0) + b"\0" * 4
    out += I(3) + b"".join(beat({4: note(3, gp5=False)}, gp5=False) for _ in range(2)) + \
        beat({1: note(2, gp5=False)}, gp5=False)
    return out


def test_gp5_reads_tracks_measures_and_notes():
    from engine.formats.musician_files.guitarpro import is_gp_bytes, read_gp
    from engine.formats.notation.model import performed

    data = gp5_file(capo=2)
    assert is_gp_bytes(data[:64])
    tab = read_gp(data)
    score = tab.score
    assert tab.format == "Guitar Pro 5" and tab.version == "v5.10" and score.title == "Riff"
    assert tab.info["artist"] == "The Band" and tab.markers == [("1", "Intro")]
    lead, drums = score.parts
    assert lead.name == "Lead" and lead.tuning == (40, 45, 50, 55, 59, 64) and lead.capo == 2 and lead.program == 29
    assert drums.drums and not drums.tuning
    assert [m.time for m in score.measures] == [(4, 4), (4, 4)]
    assert score.measures[0].repeat_start and score.measures[1].repeat_end == 2 and score.measures[1].endings == (1,)
    assert score.measures[0].tempos == [(Fraction(0), 100.0)] and score.measures[1].tempos == [(Fraction(0), 140.0)]
    first = lead.notes[0]
    assert first.pitches == (66,) and first.frets == ((66, 1, 0),)              # E4 + capo 2
    assert lead.notes[1].pitches == (57, 61)                                     # G3 + B3 with capo
    tied = lead.notes[2]
    assert tied.pitches == (52,) and 52 in tied.ties and lead.notes[3].pitches == (52,)
    assert len(lead.notes) == 5                                                  # the dead note is left out
    assert lead.notes[4].start == 4 and lead.notes[4].duration == 2 and lead.notes[4].pitches == (62,)
    assert [n.pitches for n in drums.notes] == [(36,), (38,), (42,)]
    played, _ = performed(score)
    assert sum(1 for n in played[0] if n.pitch == 52) == 2                       # tie merged, played twice (repeat)


def test_gp3_and_damaged_files():
    from engine.formats.musician_files.guitarpro import read_gp

    tab = read_gp(gp3_file())
    bass = tab.score.parts[0]
    assert tab.format == "Guitar Pro 3" and bass.tuning == (28, 33, 38, 43) and bass.program == 33
    assert tab.score.measures[0].time == (3, 4) and tab.score.measures[0].key == (1, False)
    assert [n.pitches for n in bass.notes] == [(31,), (31,), (45,)]
    assert tab.score.measures[0].tempos[0][1] == 90.0
    with pytest.raises(TabError):
        read_gp(gp5_file()[:-40])
    with pytest.raises(TabError):
        read_gp(b"\x18FICHIER GUITAR PRO v1.00" + b"\0" * 40)
    with pytest.raises(TabError):
        read_gp(b"junk" * 20)


# --------------------------------------------------------------------------- #
# GPIF: Guitar Pro 6 and 7
# --------------------------------------------------------------------------- #

GPIF = b"""<?xml version="1.0" encoding="utf-8"?>
<GPIF><Score><Title><![CDATA[Six]]></Title><Artist><![CDATA[Seven]]></Artist></Score>
<MasterTrack><Automations><Automation><Type>Tempo</Type><Bar>0</Bar><Position>0</Position><Value>90 2</Value></Automation>
<Automation><Type>Tempo</Type><Bar>1</Bar><Position>0.5</Position><Value>60 1</Value></Automation></Automations></MasterTrack>
<Tracks><Track id="0"><Name>Gtr</Name><Properties><Property name="Tuning"><Pitches>38 45 50 55 59 64</Pitches></Property>
<Property name="CapoFret"><Fret>0</Fret></Property></Properties><GeneralMidi><Program>27</Program><PrimaryChannel>0</PrimaryChannel></GeneralMidi></Track>
<Track id="1"><Name>Kit</Name><InstrumentSet><Type>drumKit</Type></InstrumentSet></Track></Tracks>
<MasterBars><MasterBar><Key><AccidentalCount>-1</AccidentalCount><Mode>Minor</Mode></Key><Time>3/4</Time><Bars>0 2</Bars>
<Section><Text>Verse</Text></Section></MasterBar>
<MasterBar><Time>3/4</Time><Repeat start="false" end="true" count="3"/><Bars>1 3</Bars></MasterBar></MasterBars>
<Bars><Bar id="0"><Voices>0 -1 -1 -1</Voices></Bar><Bar id="1"><Voices>1 -1 -1 -1</Voices></Bar>
<Bar id="2"><Voices>2 -1 -1 -1</Voices></Bar><Bar id="3"><Voices>-1 -1 -1 -1</Voices></Bar></Bars>
<Voices><Voice id="0"><Beats>0 1</Beats></Voice><Voice id="1"><Beats>2</Beats></Voice><Voice id="2"><Beats>3</Beats></Voice></Voices>
<Beats><Beat id="0"><Rhythm ref="0"/><Notes>0 1</Notes></Beat><Beat id="1"><Rhythm ref="1"/><Notes>2</Notes></Beat>
<Beat id="2"><Rhythm ref="2"/><Notes>3</Notes></Beat><Beat id="3"><Rhythm ref="2"/><Notes>4</Notes></Beat></Beats>
<Notes><Note id="0"><Properties><Property name="String"><String>0</String></Property><Property name="Fret"><Fret>0</Fret></Property></Properties></Note>
<Note id="1"><Properties><Property name="String"><String>1</String></Property><Property name="Fret"><Fret>2</Fret></Property></Properties></Note>
<Note id="2"><Tie origin="true" destination="false"/><Properties><Property name="String"><String>5</String></Property><Property name="Fret"><Fret>3</Fret></Property></Properties></Note>
<Note id="3"><Tie origin="false" destination="true"/><Properties><Property name="String"><String>5</String></Property><Property name="Fret"><Fret>3</Fret></Property></Properties></Note>
<Note id="4"><Properties><Property name="Midi"><Number>36</Number></Property></Properties></Note></Notes>
<Rhythms><Rhythm id="0"><NoteValue>Half</NoteValue></Rhythm><Rhythm id="1"><NoteValue>Quarter</NoteValue></Rhythm>
<Rhythm id="2"><NoteValue>Half</NoteValue><AugmentationDot count="1"/></Rhythm></Rhythms></GPIF>"""


def bcfs(files: dict[str, bytes]) -> bytes:
    """A BCFS file system (after its "BCFS" header): sector 0 unused, one directory sector per file, then data."""
    sector = 0x1000
    sectors = [b"\0" * sector]
    entries = []
    for name, data in files.items():
        entries.append((name, data, len(sectors)))
        sectors.append(b"")                                    # the entry, filled below
    for index, (name, data, slot) in enumerate(entries):
        first = len(sectors)
        chunks = [data[i:i + sector].ljust(sector, b"\0") for i in range(0, len(data), sector)] or [b"\0" * sector]
        pointers = b"".join(struct.pack("<i", first + n) for n in range(len(chunks))) + struct.pack("<i", 0)
        entry = struct.pack("<i", 2) + name.encode().ljust(0x88, b"\0")[:0x88] + struct.pack("<i", len(data))
        entry = entry.ljust(0x94, b"\0") + pointers
        sectors[slot] = entry.ljust(sector, b"\0")
        sectors += chunks
    return b"".join(sectors)


class BitWriter:
    def __init__(self):
        self.bits: list[int] = []

    def write(self, value: int, count: int) -> None:                      # most significant bit first
        self.bits += [(value >> (count - 1 - i)) & 1 for i in range(count)]

    def write_reversed(self, value: int, count: int) -> None:             # least significant bit first
        self.bits += [(value >> i) & 1 for i in range(count)]

    def bytes(self) -> bytes:
        padded = self.bits + [0] * (-len(self.bits) % 8)
        return bytes(int("".join(map(str, padded[i:i + 8])), 2) for i in range(0, len(padded), 8))


def bcfz(data: bytes) -> bytes:
    """BCFZ compression: literal runs of up to 3 bytes, and a back reference for every repeated 8-byte block."""
    writer = BitWriter()
    position = 0
    while position < len(data):
        found = data.rfind(data[position:position + 8], max(0, position - 4000), position) if position + 8 <= len(data) else -1
        if found >= 0 and position - found >= 8:
            writer.write(1, 1)
            writer.write(12, 4)
            writer.write_reversed(position - found, 12)
            writer.write_reversed(8, 12)
            position += 8
            continue
        run = data[position:position + 3]
        writer.write(0, 1)
        writer.write_reversed(len(run), 2)
        for byte in run:
            writer.write(byte, 8)
        position += len(run)
    return b"BCFZ" + struct.pack("<i", len(data)) + writer.bytes()


def test_gpx_bcfs_bcfz_and_gp7(tmp_path):
    from engine.formats.musician_files import kind_of
    from engine.formats.musician_files.gpif import bcfz_decompress, read_gp7, read_gpx

    system = b"BCFS" + bcfs({"misc.xml": b"<x/>", "score.gpif": GPIF})
    compressed = bcfz(system)
    assert len(compressed) < len(system) and bcfz_decompress(compressed[4:]) == system
    for name, data in (("plain.gpx", system), ("packed.gpx", compressed)):
        path = tmp_path / name
        path.write_bytes(data)
        assert kind_of(path) == "tab"
        tab = read_gpx(path)
        check_gpif(tab)
        assert tab.format == "Guitar Pro 6 (.gpx)"
    archive = tmp_path / "song.gp"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("Content/score.gpif", GPIF)
        handle.writestr("VERSION", "7.0")
    assert kind_of(archive) == "tab"
    check_gpif(read_gp7(archive))
    gps = tmp_path / "walk.gpx"
    gps.write_text('<?xml version="1.0"?><gpx version="1.1"><trk><trkseg/></trk></gpx>')
    assert kind_of(gps) is None                                  # a GPS track stays engine/formats/geodata's
    empty = tmp_path / "empty.gp"
    with zipfile.ZipFile(empty, "w") as handle:
        handle.writestr("other.txt", "x")
    with pytest.raises(TabError, match="Content/score.gpif"):
        read_gp7(empty)


def check_gpif(tab) -> None:
    score = tab.score
    guitar, kit = score.parts
    assert score.title == "Six" and tab.info["artist"] == "Seven" and tab.markers == [("1", "Verse")]
    assert guitar.tuning == (38, 45, 50, 55, 59, 64) and guitar.program == 27 and kit.drums
    assert score.measures[0].time == (3, 4) and score.measures[0].key == (-1, True)
    assert score.measures[1].repeat_end == 3
    assert score.measures[0].tempos == [(Fraction(0), 90.0)]
    assert score.measures[1].tempos == [(Fraction(3, 2), 30.0)]           # 60 eighths per minute, half-way
    chord, high, held = guitar.notes
    assert chord.pitches == (38, 47) and set(chord.frets) == {(38, 6, 0), (47, 5, 2)}
    assert high.pitches == (67,) and 67 in high.ties and held.pitches == (67,) and held.duration == 3
    assert [n.pitches for n in kit.notes] == [(36,)]


# --------------------------------------------------------------------------- #
# ASCII tabs, JSON, frets, MusicXML with TAB
# --------------------------------------------------------------------------- #

ASCII = """Intro riff (drop D)
D|-------0-------|---------------|
B|-----1---1-----|-----3---------|
G|---0-------0---|---0---0-------|
D|-2-----------2-|-0-------0-----|
A|---------------|---------------|
D|---------------|-----------12--|

some lyrics here
"""


def test_ascii_tab_read_and_written():
    from engine.formats.musician_files.tab import looks_like_ascii_tab, read_ascii_tab, write_ascii_tab

    assert looks_like_ascii_tab(ASCII) and not looks_like_ascii_tab("just text\n---\n")
    tab = read_ascii_tab(ASCII, "Intro")
    part = tab.score.parts[0]
    assert part.tuning == (38, 45, 50, 55, 59, 62)                 # labels: D A D G B D
    assert len(tab.score.measures) == 2 and len(part.notes) == 13
    first = part.notes[0]
    assert first.start == 0 and first.pitches == (52,) and first.frets == ((52, 4, 2),)
    assert part.notes[-1].pitches == (50,) and part.notes[-1].frets == ((50, 6, 12),)       # two-digit fret
    written = write_ascii_tab(tab.score, 0)
    again = read_ascii_tab(written)
    assert [n.pitches for n in again.score.parts[0].notes] == [n.pitches for n in part.notes]
    with pytest.raises(TabError):
        read_ascii_tab("no tab at all")


def test_json_tab_and_assigned_frets():
    from engine.formats.musician_files.tab import assign_frets, from_json, parse_tuning
    from engine.formats.notation.model import Note, Part

    tab = from_json({"title": "J", "tempo": 80, "time_signature": "3/4", "tracks": [
        {"name": "Bass", "tuning": "bass", "notes": [{"start": 0, "duration": 1, "string": 4, "fret": 0},
                                                     {"start": 1, "duration": 2, "frets": [[1, 5], [2, 7]]}]}]})
    part = tab.score.parts[0]
    assert part.tuning == (28, 33, 38, 43) and [n.pitches for n in part.notes] == [(28,), (45, 48)]
    assert tab.score.measures[0].time == (3, 4) and tab.score.measures[0].tempos[0][1] == 80
    for bad, text in (({"tracks": []}, "tracks"), ({"tracks": [{"notes": [{"string": 9, "fret": 0}]}]}, "string 1-6"),
                      ({"tracks": [{"tuning": "weird", "notes": []}]}, "tuning"), ({"tracks": [{"notes": []}]}, "no notes")):
        with pytest.raises(TabError, match=text):
            from_json(bad)
    melody = Part("M", notes=[Note(Fraction(0), Fraction(1), (64,)), Note(Fraction(1), Fraction(1), (60, 67)),
                              Note(Fraction(2), Fraction(1), (20,))])
    missing = assign_frets(melody, parse_tuning("standard"))
    assert missing == 1 and melody.notes[0].frets == ((64, 1, 0),)
    strings = {s for _, s, _ in melody.notes[1].frets}
    assert len(strings) == 2 and all(p == parse_tuning("standard")[6 - s] + f for p, s, f in melody.notes[1].frets)


def test_musicxml_tab_staff_round_trip():
    from engine.formats.musician_files.tab import read_ascii_tab
    from engine.formats.notation.model import performed
    from engine.formats.notation.musicxml import parse_musicxml, write_musicxml

    score = read_ascii_tab(ASCII, "Intro").score
    both = write_musicxml(score)
    assert "<staves>2</staves>" in both and "<sign>TAB</sign>" in both and '<staff-tuning line="1">' in both
    assert "<technical><string>4</string><fret>2</fret></technical>" in both and "<clef-octave-change>-1" in both
    for text in (both, write_musicxml(score, "tab")):
        back = parse_musicxml(text.encode())
        part = back.parts[0]
        assert part.tuning == (38, 45, 50, 55, 59, 62)
        played = [(n.pitch, n.start, n.duration) for n in performed(back)[0][0]]
        assert played == [(n.pitch, n.start, n.duration) for n in performed(score)[0][0]]     # no duplicates
        assert part.notes[0].frets == ((52, 4, 2),)
    assert "<staves>" not in write_musicxml(score, "tab")


# --------------------------------------------------------------------------- #
# The tool and the reading
# --------------------------------------------------------------------------- #

def make_context(services, conversation_id="tabs"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def run_tool(services, arguments):
    from engine.tools.media.musician_files import ConvertTablatureTool

    context = make_context(services)
    return asyncio.run(ConvertTablatureTool().run(arguments, context)), context


def test_convert_tablature_from_gp5_ascii_json_and_score(services, tmp_path):
    from engine.formats.midi.smf import read_midi
    from engine.formats.notation.musicxml import read_musicxml

    gp5 = tmp_path / "riff.gp5"
    gp5.write_bytes(gp5_file())
    result, context = run_tool(services, {"source": str(gp5), "formats": ["musicxml", "midi", "tab", "png"]})
    assert result.ok, result.output
    assert sorted(Path(f).name for f in result.files) == ["Riff.mid", "Riff.musicxml", "Riff_pianoroll.png", "Riff_tab.txt"]
    outputs = context.workspace / "outputs"
    back = read_musicxml(outputs / "Riff.musicxml")
    assert back.parts[0].tuning == (40, 45, 50, 55, 59, 64) and back.parts[0].notes[0].frets
    assert len(read_midi(outputs / "Riff.mid").tracks) >= 3
    assert "E|0-" in (outputs / "Riff_tab.txt").read_text()
    only, _ = run_tool(services, {"source": str(gp5), "tracks": [2], "formats": ["tab"]})
    assert "No ASCII tab: no track has strings" in only.output
    text, _ = run_tool(services, {"text": ASCII, "filename": "intro", "formats": ["musicxml"]})
    assert text.ok and [Path(f).name for f in text.files] == ["intro.musicxml"]
    made, _ = run_tool(services, {"tab": {"title": "Made", "tracks": [{"notes": [{"start": 0, "duration": 4, "string": 6, "fret": 3}]}]}})
    assert made.ok and "Made.musicxml" in made.output
    score = tmp_path / "tune.abc"
    score.write_text("X:1\nT:Tune\nM:4/4\nL:1/4\nK:C\nc d e f|g4|]\n")
    converted, _ = run_tool(services, {"source": str(score), "tuning": "standard", "formats": ["tab"]})
    assert converted.ok, converted.output
    assert "frets assigned" in converted.output


@pytest.mark.parametrize("arguments, expected", [
    ({}, "give a source file"), ({"text": "nothing"}, "no tablature found"),
    ({"source": "/no/such.gp5"}, "file not found"), ({"text": ASCII, "formats": ["gp5"]}, "unknown formats gp5"),
])
def test_errors_are_readable(services, arguments, expected):
    result, _ = run_tool(services, arguments)
    assert not result.ok and expected in result.output, result.output


def test_inspect_summarize_and_upload_describe_tablatures(services, tmp_path):
    from engine.api.routes.files.files import describe_musicfile_upload
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    gp5 = tmp_path / "riff.gp5"
    gp5.write_bytes(gp5_file())
    context = make_context(services)
    for tool in (InspectFileTool(), SummarizeDocumentTool()):
        result = asyncio.run(tool.run({"path": str(gp5)}, context))
        assert result.ok, result.output
        for expected in ("Tablature file riff.gp5 (Guitar Pro 5 v5.10)", "Lead: 6 strings, tuning E2 A2 D3 G3 B3 E4 (standard E)",
                         "Markers: measure 1: Intro", "Drums: drums", "Tab of 'Lead'"):
            assert expected in result.output, (tool.name, expected)
        assert [Path(f).name for f in result.files] == ["riff_pianoroll.png"]
    broken = tmp_path / "broken.gp5"
    broken.write_bytes(gp5_file()[:200])
    assert asyncio.run(InspectFileTool().run({"path": str(broken)}, context)).output.startswith("ERROR")
    info = services.files.save_bytes("upload-tab", "riff.gp5", gp5_file())
    described = asyncio.run(describe_musicfile_upload(services, info))
    assert described["description"].startswith('Guitar Pro 5, "Riff" by The Band, 2 tracks (Lead, Drums), 2 measures')
