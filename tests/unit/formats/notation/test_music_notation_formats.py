"""
engine/formats/notation: reading and writing of sheet-music files, on files crafted here.

  - MusicXML partwise: part list (names, MIDI programs, drums), divisions, key / time / tempo, chords, a second voice
    after <backup>, ties, lyrics, a transposing instrument (written -> sounding pitch), grace notes left out,
    repeats with volta endings unrolled for listening; timewise gives the same score; .mxl through
    META-INF/container.xml (and without it); entity declarations and broken XML refused;
  - ABC: header fields, default unit length, keys with modes and explicit accidentals, bar-local accidentals,
    octaves, lengths, rests, chords, ties, broken rhythm, tuplets, repeats and endings, multi-measure rests, voices,
    inline fields, w: lyrics, several tunes in one file;
  - MuseScore 3 (.mscx: Tuplet / endTuplet, Tie, startRepeat / endRepeat, volta) and 4 (.mscz zip with a container,
    concertKey, Spanner ties), MuseScore 2 tuplets by id;
  - round trips: JSON -> MusicXML -> read, JSON -> ABC -> read, MIDI -> notation -> MIDI keep the same played notes;
    MusicXML -> ABC -> MusicXML keeps repeats and lyrics.
"""

from __future__ import annotations

import zipfile
from fractions import Fraction as F

import pytest

from engine.formats.midi import analysis, smf
from engine.formats.notation import NotationError, is_score_file, read_scores
from engine.formats.notation.abc import parse_abc, parse_key, write_abc
from engine.formats.notation.convert import from_json, from_midi, parse_grid, to_midi
from engine.formats.notation.model import performed, play_order
from engine.formats.notation.musescore import parse_musescore
from engine.formats.notation.musicxml import parse_musicxml, write_musicxml

PARTWISE = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">
<score-partwise version="4.0">
  <work><work-title>Little Song</work-title></work>
  <identification><creator type="composer">Anna Rossi</creator></identification>
  <part-list>
    <score-part id="P1"><part-name>Voice</part-name>
      <score-instrument id="P1-I1"><instrument-name>Soprano</instrument-name></score-instrument>
      <midi-instrument id="P1-I1"><midi-channel>1</midi-channel><midi-program>54</midi-program></midi-instrument>
    </score-part>
    <score-part id="P2"><part-name>Clarinet in Bb</part-name>
      <midi-instrument id="P2-I1"><midi-channel>2</midi-channel><midi-program>72</midi-program></midi-instrument>
    </score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes><divisions>2</divisions><key><fifths>1</fifths><mode>major</mode></key>
        <time><beats>3</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>
      <barline location="left"><repeat direction="forward"/></barline>
      <direction><direction-type><metronome><beat-unit>quarter</beat-unit><per-minute>90</per-minute></metronome></direction-type></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice><type>quarter</type>
        <lyric number="1"><syllabic>begin</syllabic><text>Hel</text></lyric></note>
      <note><grace/><pitch><step>A</step><octave>4</octave></pitch><voice>1</voice><type>eighth</type></note>
      <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>2</duration><voice>1</voice>
        <lyric number="1"><syllabic>end</syllabic><text>lo</text></lyric></note>
      <note><pitch><step>B</step><octave>4</octave></pitch><duration>2</duration><tie type="start"/><voice>1</voice></note>
      <note><chord/><pitch><step>D</step><octave>5</octave></pitch><duration>2</duration><voice>1</voice></note>
      <backup><duration>6</duration></backup>
      <note><pitch><step>D</step><octave>4</octave></pitch><duration>6</duration><voice>2</voice></note>
    </measure>
    <measure number="2">
      <barline location="left"><ending number="1" type="start"/></barline>
      <note><pitch><step>B</step><octave>4</octave></pitch><duration>2</duration><tie type="stop"/><voice>1</voice></note>
      <note><rest/><duration>4</duration><voice>1</voice></note>
      <barline location="right"><ending number="1" type="stop"/><repeat direction="backward"/></barline>
    </measure>
    <measure number="3">
      <barline location="left"><ending number="2" type="start"/></barline>
      <direction><direction-type><words>slower</words></direction-type><sound tempo="60"/></direction>
      <note><pitch><step>G</step><octave>4</octave></pitch><duration>6</duration><voice>1</voice></note>
      <barline location="right"><ending number="2" type="discontinue"/></barline>
    </measure>
  </part>
  <part id="P2">
    <measure number="1">
      <attributes><divisions>1</divisions><transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose></attributes>
      <note><pitch><step>A</step><octave>4</octave></pitch><duration>3</duration><voice>1</voice></note>
    </measure>
    <measure number="2"><note><rest/><duration>3</duration></note></measure>
    <measure number="3"><note><pitch><step>A</step><octave>4</octave></pitch><duration>3</duration></note></measure>
  </part>
</score-partwise>
"""


def notes_of(part):
    return [(n.start, n.duration, n.pitches) for n in part.notes]


def played(score):
    parts, _ = performed(score)
    return [[(n.pitch, n.start, n.duration) for n in part] for part in parts]


# --------------------------------------------------------------------------- #
# MusicXML
# --------------------------------------------------------------------------- #

def test_musicxml_partwise_is_read():
    score = parse_musicxml(PARTWISE.encode())
    assert score.title == "Little Song" and score.composer == "Anna Rossi"
    voice, clarinet = score.parts
    assert (voice.name, voice.program, voice.instrument) == ("Voice", 53, "Soprano")
    assert clarinet.program == 71
    first = score.measures[0]
    assert first.time == (3, 4) and first.key == (1, False) and first.tempos == [(F(0), 90.0)]
    assert first.repeat_start and score.measures[1].repeat_end == 2
    assert score.measures[1].endings == (1,) and score.measures[2].endings == (2,)
    assert score.measures[2].tempos == [(F(0), 60.0)]
    # grace note left out; F#; chord B4+D5 with a tie on B4; voice 2 after backup
    assert [(n.start, n.pitches, n.voice) for n in voice.notes][:4] == [
        (F(0), (67,), 1), (F(0), (62,), 2), (F(1), (66,), 1), (F(2), (71, 74), 1)]
    tied = voice.notes[3]
    assert tied.ties == (71,)
    assert voice.notes[1].duration == 3
    assert voice.notes[0].lyric == "Hel-" and voice.notes[2].lyric == "lo"
    # the clarinet sounds a major second lower than written
    assert clarinet.notes[0].pitches == (67,)


def test_musicxml_repeats_and_ties_when_played():
    score = parse_musicxml(PARTWISE.encode())
    assert play_order(score.measures) == [0, 1, 0, 2]
    voice = played(score)[0]
    b4 = [n for n in voice if n[0] == 71]
    # B4 tied over the bar: one note of 2 beats, played twice (first ending each pass... the second pass skips it)
    assert b4 == [(71, F(2), F(2)), (71, F(8), F(1))]
    midi = to_midi(score)
    timing = analysis.Timing(midi)
    assert [round(timing.bpm(t), 3) for _, t in timing.tempos] == [90.0, 60.0]
    lyrics = [e.text() for t in midi.tracks for e in t.events if e.type == "meta" and e.meta_type == smf.META_LYRIC]
    assert lyrics == ["Hel-", "lo", "Hel-", "lo"]


def test_musicxml_timewise_gives_the_same_score():
    score = parse_musicxml(PARTWISE.encode())
    timewise = ['<?xml version="1.0"?><score-timewise version="4.0"><work><work-title>Little Song</work-title></work>',
                '<part-list><score-part id="P1"><part-name>Voice</part-name></score-part>'
                '<score-part id="P2"><part-name>Clarinet in Bb</part-name></score-part></part-list>']
    from xml.etree import ElementTree

    root = ElementTree.fromstring(PARTWISE.split("?>", 1)[1].split(">", 1)[1])
    parts = root.findall("part")
    for index in range(3):
        timewise.append(f'<measure number="{index + 1}">')
        for part in parts:
            body = "".join(ElementTree.tostring(child, encoding="unicode") for child in part.findall("measure")[index])
            timewise.append(f'<part id="{part.get("id")}">{body}</part>')
        timewise.append("</measure>")
    timewise.append("</score-timewise>")
    other = parse_musicxml("".join(timewise).encode())
    assert [notes_of(p) for p in other.parts] == [notes_of(p) for p in score.parts]
    assert [m.repeat_end for m in other.measures] == [m.repeat_end for m in score.measures]


def test_mxl_with_and_without_container(tmp_path):
    with_container = tmp_path / "song.mxl"
    with zipfile.ZipFile(with_container, "w") as archive:
        archive.writestr("META-INF/container.xml", '<?xml version="1.0"?><container><rootfiles>'
                         '<rootfile full-path="scores/song.xml" media-type="application/vnd.recordare.musicxml+xml"/>'
                         "</rootfiles></container>")
        archive.writestr("scores/song.xml", PARTWISE)
        archive.writestr("scores/other.xml", "<not-a-score/>")
    bare = tmp_path / "bare.mxl"
    with zipfile.ZipFile(bare, "w") as archive:
        archive.writestr("song.musicxml", PARTWISE)
    for path in (with_container, bare):
        assert is_score_file(path)
        [score] = read_scores(path)
        assert score.title == "Little Song" and len(score.parts) == 2
    empty = tmp_path / "empty.mxl"
    with zipfile.ZipFile(empty, "w") as archive:
        archive.writestr("readme.txt", "x")
    with pytest.raises(NotationError, match="without a score"):
        read_scores(empty)
    junk = tmp_path / "junk.mxl"
    junk.write_bytes(b"not a zip")
    with pytest.raises(NotationError):
        read_scores(junk)


def test_xml_is_a_score_only_when_its_root_says_so(tmp_path):
    score = tmp_path / "song.xml"
    score.write_text(PARTWISE)
    other = tmp_path / "config.xml"
    other.write_text("<config><a>1</a></config>")
    assert is_score_file(score) and not is_score_file(other)


def test_hostile_and_broken_musicxml_refused():
    bomb = ('<?xml version="1.0"?><!DOCTYPE score-partwise [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]>'
            "<score-partwise><work><work-title>&b;</work-title></work></score-partwise>")
    with pytest.raises(NotationError, match="entity"):
        parse_musicxml(bomb.encode())
    with pytest.raises(NotationError, match="not well formed"):
        parse_musicxml(b"<score-partwise><part>")
    with pytest.raises(NotationError, match="not a MusicXML score"):
        parse_musicxml(b"<html/>")


# --------------------------------------------------------------------------- #
# ABC
# --------------------------------------------------------------------------- #

ABC_FILE = r"""%abc-2.1
Free text before the tunes is ignored.

X:1
T:The Kesh
T:Kesh Jig
C:Trad.
M:6/8
L:1/8
Q:3/8=100
R:jig
K:G
|:GAG GAB|ABA ABd|edd gdd|1 edB dBA:|2 edB A3||
w: one two three

X:2
T:Dorian Tune
M:4/4
K:A dor
A>B c<d (3efg a2|^c c =c2 [CEG]2 z2|Z2|e,2 e'2 E-E D2|]

X:3
T:Two Voices
M:3/4
L:1/4
V:1 name="Upper"
V:2 name="Lower" clef=bass
K:F
V:1
%%MIDI program 40
c d e | [K:D] f3 |
w: la li lo lu
V:2
%%MIDI program 42
F,3 | B,3 |
"""


def test_abc_reads_every_tune_of_a_file():
    tunes = parse_abc(ABC_FILE)
    assert [t.title for t in tunes] == ["The Kesh", "Dorian Tune", "Two Voices"]
    kesh = tunes[0]
    assert kesh.composer == "Trad." and kesh.source_format == "ABC"
    first = kesh.measures[0]
    assert first.time == (6, 8) and first.key == (1, False) and first.tempos == [(F(0), 150.0)]   # 3/8 = 100 -> 150 quarters
    assert first.repeat_start and kesh.measures[3].repeat_end == 2
    assert kesh.measures[3].endings == (1,) and kesh.measures[4].endings == (2,)
    melody = kesh.parts[0]
    # G A G with L:1/8 = half beats; key G: F is sharp
    assert [(n.pitches[0], n.duration) for n in melody.notes[:3]] == [(67, F(1, 2)), (69, F(1, 2)), (67, F(1, 2))]
    assert [n.lyric for n in melody.notes[:4]] == ["one", "two", "three", ""]
    assert play_order(kesh.measures) == [0, 1, 2, 3, 0, 1, 2, 4]
    assert melody.notes[-1].duration == F(3, 2)


def test_abc_rhythm_accidentals_and_keys():
    tune = parse_abc(ABC_FILE)[1]
    assert tune.measures[0].key == (1, False)                   # A dorian: the notes of G major
    assert parse_key("A dor") == (1, False, {}) and parse_key("Am") == (0, True, {})
    assert parse_key("D mix") == (1, False, {}) and parse_key("Bb") == (-2, False, {})
    assert parse_key("D exp ^f _b")[2] == {"F": 1, "B": -1}
    notes = tune.parts[0].notes
    # A>B c<d: 3/4 + 1/4, 1/4 + 3/4 (default L = 1/8: the eighth is half a beat)
    assert [(n.pitches[0], n.duration) for n in notes[:4]] == [(69, F(3, 4)), (71, F(1, 4)), (72, F(1, 4)), (74, F(3, 4))]
    # (3efg: three eighths in the time of two
    assert [n.duration for n in notes[4:7]] == [F(1, 3)] * 3 and notes[7].start == 3
    # bar 2: ^c sharpens the following c in the bar, =c cancels it; then a chord and a rest
    assert [n.pitches for n in notes[8:11]] == [(73,), (73,), (72,)]
    assert notes[11].pitches == (60, 64, 67) and notes[11].duration == 1
    # Z2: two whole-measure rests; then octave marks and a tie
    assert tune.measures[2].length == 4 and tune.measures[3].length == 4
    last = [n for n in notes if n.start >= 16]
    assert [n.pitches[0] for n in last] == [64, 88, 64, 64, 62] and last[2].ties == (64,)
    merged = played(tune)[0]
    assert (64, F(18), F(1)) in merged                       # E-E (two eighths) merged into one note


def test_abc_voices_programs_and_inline_key():
    tune = parse_abc(ABC_FILE)[2]
    upper, lower = tune.parts
    assert (upper.name, upper.program, lower.name, lower.program) == ("Upper", 40, "Lower", 42)
    assert [n.pitches[0] for n in upper.notes] == [72, 74, 76, 78]          # f is sharp after [K:D]
    assert [n.lyric for n in upper.notes] == ["la", "li", "lo", "lu"]
    assert tune.measures[1].key == (2, False)
    assert [(n.start, n.pitches[0]) for n in lower.notes] == [(F(0), 53), (F(3), 58)]


def test_abc_without_tunes_is_refused():
    with pytest.raises(NotationError, match="no ABC tune"):
        parse_abc("just some text\nwithout music fields\n")


# --------------------------------------------------------------------------- #
# MuseScore
# --------------------------------------------------------------------------- #

MSCX3 = """<?xml version="1.0" encoding="UTF-8"?>
<museScore version="3.02">
  <Score>
    <Division>480</Division>
    <metaTag name="composer">Bach</metaTag>
    <metaTag name="workTitle">Minuet</metaTag>
    <Part><Staff id="1"><StaffType group="pitched"/></Staff><trackName>Piano</trackName>
      <Instrument><longName>Piano</longName><Channel><program value="0"/></Channel></Instrument></Part>
    <Part><Staff id="2"><StaffType group="percussion"/></Staff><trackName>Drumset</trackName>
      <Instrument><longName>Drumset</longName><useDrumset>1</useDrumset></Instrument></Part>
    <Staff id="1">
      <VBox><Text><style>Title</style><text>Minuet in G</text></Text></VBox>
      <Measure><startRepeat/>
        <voice>
          <KeySig><accidental>1</accidental></KeySig>
          <TimeSig><sigN>3</sigN><sigD>4</sigD></TimeSig>
          <Tempo><tempo>2</tempo><text>q = 120</text></Tempo>
          <Chord><durationType>half</durationType><Lyrics><syllabic>begin</syllabic><text>Min</text></Lyrics>
            <Note><pitch>74</pitch><tpc>16</tpc></Note></Chord>
          <Chord><acciaccatura/><durationType>eighth</durationType><Note><pitch>76</pitch></Note></Chord>
          <Tuplet><normalNotes>2</normalNotes><actualNotes>3</actualNotes><baseNote>eighth</baseNote></Tuplet>
          <Chord><durationType>eighth</durationType><Note><pitch>67</pitch></Note></Chord>
          <Chord><durationType>eighth</durationType><Note><pitch>69</pitch></Note></Chord>
          <Chord><durationType>eighth</durationType><Note><pitch>71</pitch><Tie/></Note></Chord>
          <endTuplet/>
        </voice>
        <voice><Chord><dots>1</dots><durationType>half</durationType><Note><pitch>55</pitch></Note><Note><pitch>59</pitch></Note></Chord></voice>
      </Measure>
      <Measure><endRepeat>2</endRepeat>
        <voice>
          <Chord><durationType>quarter</durationType><Note><pitch>71</pitch></Note></Chord>
          <Rest><durationType>half</durationType></Rest>
        </voice>
      </Measure>
      <Measure len="1/4"><voice><Chord><durationType>quarter</durationType><Note><pitch>67</pitch></Note></Chord></voice></Measure>
    </Staff>
    <Staff id="2">
      <Measure><voice><Chord><durationType>quarter</durationType><Note><pitch>36</pitch></Note></Chord>
        <Rest><durationType>half</durationType></Rest></voice></Measure>
      <Measure><voice><Rest><durationType>measure</durationType><duration>3/4</duration></Rest></voice></Measure>
      <Measure len="1/4"><voice><Rest><durationType>quarter</durationType></Rest></voice></Measure>
    </Staff>
  </Score>
</museScore>
"""

MSCX4 = """<?xml version="1.0" encoding="UTF-8"?>
<museScore version="4.20">
  <Score>
    <Part id="1"><Staff id="1"/><trackName>Violin</trackName>
      <Instrument id="violin"><longName>Violin</longName><Channel><program value="40"/></Channel></Instrument></Part>
    <Staff id="1">
      <Measure>
        <voice>
          <KeySig><concertKey>-3</concertKey><mode>minor</mode></KeySig>
          <TimeSig><sigN>2</sigN><sigD>4</sigD></TimeSig>
          <Spanner type="Volta"><Volta><endings>1</endings></Volta><next><location><measures>1</measures></location></next></Spanner>
          <Chord><durationType>quarter</durationType><Note><pitch>60</pitch>
            <Spanner type="Tie"><Tie/><next><location><fractions>1/4</fractions></location></next></Spanner></Note></Chord>
          <Chord><durationType>quarter</durationType><Note><pitch>60</pitch>
            <Spanner type="Tie"><prev><location><fractions>-1/4</fractions></location></prev></Spanner></Note></Chord>
        </voice>
      </Measure>
      <Measure><voice><Chord><durationType>half</durationType><Note><pitch>63</pitch></Note></Chord></voice></Measure>
    </Staff>
  </Score>
</museScore>
"""


def test_musescore_3_is_read():
    score = parse_musescore(MSCX3.encode())
    assert score.title == "Minuet" and score.composer == "Bach" and score.source_format == "MuseScore 3.02"
    piano, drums = score.parts
    assert (piano.name, piano.program, piano.drums, drums.drums) == ("Piano", 0, False, True)
    first = score.measures[0]
    assert first.time == (3, 4) and first.key == (1, False) and first.tempos == [(F(0), 120.0)]
    assert first.repeat_start and score.measures[1].repeat_end == 2
    assert score.measures[2].length == 1                          # len="1/4": a short last measure
    upper = [(n.start, n.duration, n.pitches) for n in piano.notes if n.voice == 1]
    assert upper[:4] == [(F(0), F(2), (74,)), (F(2), F(1, 3), (67,)), (F(7, 3), F(1, 3), (69,)), (F(8, 3), F(1, 3), (71,))]
    assert piano.notes[0].voice == 1 and piano.notes[0].lyric == "Min-"
    lower = [n for n in piano.notes if n.voice == 2]
    assert lower[0].pitches == (55, 59) and lower[0].duration == 3
    assert [n.pitches for n in drums.notes] == [(36,)]
    assert (71, F(8, 3), F(4, 3)) in played(score)[0]              # tied into the next measure


def test_musescore_4_mscz(tmp_path):
    path = tmp_path / "violin.mscz"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="violin.mscx"/>'
                         "</rootfiles></container>")
        archive.writestr("violin.mscx", MSCX4)
        archive.writestr("score_style.mss", "<museScore/>")
    [score] = read_scores(path)
    assert score.source_format == "MuseScore 4.20" and score.parts[0].program == 40
    first = score.measures[0]
    assert first.key == (-3, True) and first.time == (2, 4) and first.endings == (1,)
    assert score.parts[0].notes[0].ties == (60,) and score.parts[0].notes[1].ties == ()
    assert played(score)[0][0] == (60, F(0), F(2))


def test_musescore_2_tuplets_by_id_and_wrong_files():
    old = """<museScore version="2.06"><Score><Part><Staff id="1"/><trackName>Flute</trackName></Part>
      <Staff id="1"><Measure number="1"><TimeSig><sigN>2</sigN><sigD>4</sigD></TimeSig>
        <Tuplet id="7"><normalNotes>2</normalNotes><actualNotes>3</actualNotes></Tuplet>
        <Chord><Tuplet>7</Tuplet><durationType>eighth</durationType><Note><pitch>72</pitch></Note></Chord>
        <Chord><Tuplet>7</Tuplet><durationType>eighth</durationType><Note><pitch>74</pitch></Note></Chord>
        <Chord><Tuplet>7</Tuplet><durationType>eighth</durationType><Note><pitch>76</pitch></Note></Chord>
        <Chord><durationType>quarter</durationType><Note><pitch>77</pitch></Note></Chord>
      </Measure></Staff></Score></museScore>"""
    score = parse_musescore(old.encode())
    assert [n.start for n in score.parts[0].notes] == [F(0), F(1, 3), F(2, 3), F(1)]
    with pytest.raises(NotationError, match="not a MuseScore file"):
        parse_musescore(b"<score-partwise/>")
    with pytest.raises(NotationError, match="entity"):
        parse_musescore(b'<!DOCTYPE x [<!ENTITY e "x">]><museScore><Score/></museScore>')


# --------------------------------------------------------------------------- #
# Round trips
# --------------------------------------------------------------------------- #

SONG = {"title": "Ode", "composer": "L. v. B.", "tempo": [{"beat": 0, "bpm": 96}, {"bar": 3, "bpm": 80}],
        "time_signature": "4/4", "key": "D major", "tracks": [
            {"name": "Melody", "instrument": "flute",
             "sequence": "F#4:1 F#4:1 G4:1 A4:1 A4:1 G4:1 F#4:1 E4:1 D4:1 D4:1 E4:1 F#4:1 F#4:1.5 E4:0.5 E4:3 "
                         "C#5:1/3 D5:1/3 E5:1/3 A#4:0.75 B4:0.25 B4:3",
             "lyrics": "Freu-de schö-ner Göt-ter-fun-ken, Toch-ter aus E-ly-si-um"},
            {"name": "Bass", "instrument": "cello", "notes": [{"chord": "D", "start": 0, "duration": 6},
                                                             {"chord": "A", "start": 6, "duration": 6},
                                                             {"pitch": "D2", "start": 12, "duration": 8}]},
            {"name": "Drums", "instrument": "drums", "sequence": "kick:1 snare:1 kick:1 snare:1 kick:0.5 kick:0.5"}]}


def test_json_to_musicxml_and_abc_round_trip():
    score = from_json(SONG)
    assert [p.name for p in score.parts] == ["Melody", "Bass", "Drums"] and score.composer == "L. v. B."
    assert score.parts[0].notes[0].lyric == "Freu-" and len(score.measures) == 6           # 22 beats of melody
    xml = write_musicxml(score)
    abc = write_abc(score)
    assert "<time-modification><actual-notes>3</actual-notes>" in xml and "<unpitched>" in xml
    assert "(3:2:3" in abc and "%%MIDI channel 10" in abc and "K:D" in abc and "[Q:1/4=80]" in abc
    from_xml = parse_musicxml(xml.encode())
    from_abc = parse_abc(abc)[0]
    for other in (from_xml, from_abc):
        assert played(other) == played(score)
        assert [p.program for p in other.parts] == [p.program for p in score.parts]
        assert [p.drums for p in other.parts] == [False, False, True]
        assert [m.tempos for m in other.measures] == [m.tempos for m in score.measures]
        assert [n.lyric for n in other.parts[0].notes if n.lyric][:4] == ["Freu-", "de", "schö-", "ner"]
        assert other.measures[0].key == (2, False)


def test_midi_to_notation_and_back_keeps_the_notes():
    from engine.formats.midi.score import parse_score, score_to_midi

    midi = score_to_midi(parse_score(SONG))
    score = from_midi(midi, parse_grid("auto"), "Ode")
    assert [p.name for p in score.parts] == ["Melody", "Bass", "Drums"]
    assert score.measures[0].key == (2, False) and score.measures[0].tempos == [(F(0), 96.0)]
    assert score.measures[2].tempos == [(F(0), 80.0)]
    again = to_midi(score)
    before = [(n.track, n.pitch, n.start, n.end) for n in analysis.extract_notes(midi)]
    after = [(n.track, n.pitch, n.start, n.end) for n in analysis.extract_notes(again)]
    assert before == after
    # through MusicXML and ABC as well
    for text in (write_musicxml(score),):
        assert played(parse_musicxml(text.encode())) == played(score)
    assert played(parse_abc(write_abc(score))[0]) == played(score)
    # a sixteenth grid moves the triplets
    coarse = from_midi(midi, parse_grid("1/16"))
    assert played(coarse) != played(score)
    assert parse_grid("1/8") == F(1, 2) and parse_grid("16") == F(1, 4) and parse_grid("auto") is None
    with pytest.raises(NotationError):
        parse_grid("x")


def test_written_repeats_survive_musicxml_abc_musicxml():
    score = parse_musicxml(PARTWISE.encode())
    abc = write_abc(score)
    assert "|:" in abc and ":|" in abc and "[1" in abc and "[2" in abc and "w:" in abc
    back = parse_abc(abc)[0]
    assert play_order(back.measures) == [0, 1, 0, 2]
    assert played(back) == played(score)
    xml = write_musicxml(back)
    assert '<repeat direction="forward"/>' in xml and '<ending number="2" type="start">' in xml
    final = parse_musicxml(xml.encode())
    assert played(final) == played(score)
    assert [n.lyric for n in final.parts[0].notes if n.lyric] == ["Hel-", "lo"]
