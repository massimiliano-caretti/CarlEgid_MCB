"""
Vocal and choral scores in engine/formats/notation, on files crafted here:

  - lyrics: verses in the w: syntax (hyphens, extenders, skipped notes, elisions), the places in the words, back to
    text; a note with only the older Note.lyric still has its one verse;
  - ABC: several w: lines = verses, chord symbols in quotes, %%score with brackets and voices sharing a staff
    (soprano + alto as voices of one part), clefs; written back and read again;
  - MusicXML: <lyric number> verses with syllabic / extend / elision, <harmony>, <part-group>, a grand staff, clefs;
  - the JSON score: verses per track, tracks sharing a staff, clefs, chord symbols, choir layouts with a piano
    reduction, readable errors;
  - choir: voice roles in several languages, ranges, tessitura, notes outside the usual range, layouts;
  - the description: voices with range and tessitura, verses per voice, chord symbols, the layout;
  - LilyPond: \\addlyrics / \\lyricsto, hyphens and extenders, ChoirStaff, PianoStaff, \\chordmode (a real compile when
    LilyPond is installed);
  - MEI, Humdrum **kern, NoteWorthy .nwctxt: written and read back (verses, voices, groups, triplets, accidentals),
    and hand-written files of each (MEI 5 children, kern spine splits, NoteWorthy layered staves); Capella .capx read;
  - file detection, read_scores dispatch, unsafe XML refused.
"""

from __future__ import annotations

import copy
import shutil
import subprocess
import zipfile
from fractions import Fraction as F

import pytest

from engine.formats.notation import NotationError, is_score_file, read_scores
from engine.formats.notation.abc import parse_abc, write_abc
from engine.formats.notation.convert import from_json, to_midi
from engine.formats.notation.describe import describe_score, short_description
from engine.formats.notation.lyrics import normalize, parse_verse, syllables_of, verse_text, verse_words, verses_of_part
from engine.formats.notation.model import ELISION, Note, Syllable
from engine.formats.notation.musicxml import parse_musicxml, write_musicxml

CHOIR = {"title": "Evening Hymn", "composer": "A. Choirmaster", "tempo": 80, "time_signature": "4/4", "key": "G",
         "chord_symbols": "G | D | Em C | G",
         "tracks": [
             {"name": "Soprano", "instrument": "choir aahs",
              "sequence": "B4:1 B4:1 A4:1 G4:1 A4:2 D5:2 B4:1 C5:1 B4:1 A4:1 G4:4",
              "lyrics": ["Glo-ry to the King of kings, a-men we sing_", "Peace on earth and mer-cy mild, God and sin-ners"]},
             {"name": "Alto", "instrument": "choir aahs",
              "sequence": "G4:1 G4:1 F#4:1 G4:1 F#4:2 F#4:2 G4:1 G4:1 G4:1 F#4:1 D4:4",
              "lyrics": "Glo-ry to the King of kings, a-men we sing"},
             {"name": "Tenor", "instrument": "choir aahs",
              "sequence": "D4:1 D4:1 D4:1 B3:1 D4:2 A3:2 D4:1 E4:1 D4:1 C4:1 B3:4"},
             {"name": "Bass", "instrument": "choir aahs",
              "sequence": "G3:1 G3:1 D3:1 E3:1 D3:2 D3:2 G3:1 C3:1 D3:1 D3:1 G2:4"},
         ]}

LILYPOND = shutil.which("lilypond") or next(iter(sorted(__import__("glob").glob(
    __import__("os").path.expanduser("~/.local/opt/lilypond*/bin/lilypond")), reverse=True)), None)


def choir(**changes):
    raw = copy.deepcopy(CHOIR)
    raw.update(changes)
    return from_json(raw)


def soprano_verses(part, voice=1):
    return [verse_words(pairs) for pairs in verses_of_part(part, voice)]


# --------------------------------------------------------------------------- #
# Lyrics
# --------------------------------------------------------------------------- #

def test_verse_syntax_hyphens_extenders_skips_and_elisions():
    items = parse_verse("Hal-le-lu-jah _ a~e * sing")
    syllables = [i for i in items if isinstance(i, Syllable)]
    assert [s.syllabic for s in syllables[:4]] == ["begin", "middle", "middle", "end"]
    assert syllables[3].extend and items[4] == "_"
    assert syllables[4].text == f"a{ELISION}e" and items[6] is None and syllables[5].text == "sing"
    # "--": the word goes on over a note without a syllable
    word = parse_verse("glo -- ry")
    assert word[0].syllabic == "begin" and word[1] is None and word[2].syllabic == "end"
    # normalize: only "a hyphen follows" known (MIDI tokens) -> the places in the words
    fixed = normalize([Syllable("Hap", "begin"), Syllable("py", "begin"), Syllable("day"), None, Syllable("to")])
    assert [s.syllabic if s else None for s in fixed] == ["begin", "middle", "end", None, "single"]
    assert verse_text([Syllable("Hap", "begin"), Syllable("py", "end", True), None, Syllable("a" + ELISION + "e")]) == \
        "Hap-py _ a~e"
    # the older single-token lyric is one verse
    assert syllables_of(Note(F(0), F(1), (60,), lyric="Hel-")) == (Syllable("Hel", "begin"),)


# --------------------------------------------------------------------------- #
# ABC
# --------------------------------------------------------------------------- #

ABC_CHOIR = """X:1
T:Hymn
M:3/4
L:1/4
%%score [(S A) (T B)]
V:S name="Soprano"
V:A name="Alto"
V:T name="Tenor" clef=treble-8
V:B name="Bass" clef=bass
K:G
V:S
"G"G A B | "D7"A2 G | "C/E"G2 z |]
w: Glo-ry to God, a_ *
w: Peace on~in the earth to
V:A
D F G | F2 D | E2 z |]
w: Glo-ry to God, a-men
V:T
B, D D | D2 B, | C2 z |]
V:B
G,, D, G, | D,2 G,, | C,2 z |]
"""


def test_abc_verses_chords_and_shared_staves():
    [score] = parse_abc(ABC_CHOIR)
    assert [p.name for p in score.parts] == ["Soprano/Alto", "Tenor/Bass"]
    upper, lower = score.parts
    assert upper.voice_names == {1: "Soprano", 2: "Alto"} and lower.voice_names == {1: "Tenor", 2: "Bass"}
    assert lower.clef == "" and [(g.first, g.last, g.symbol) for g in score.groups] == [(0, 1, "bracket")]
    assert [(c.start, c.text) for c in upper.chords] == [(0, "G"), (3, "D7"), (6, "C/E")]
    assert soprano_verses(upper) == ["Glory to God, a", f"Peace on{ELISION}in the earth to".replace(ELISION, " ")]
    sung = [s for _, s in verses_of_part(upper, 1)[0]]
    assert sung[4].extend and sung[5] is None
    assert soprano_verses(upper, 2) == ["Glory to God, amen"]
    # written back: %%score keeps the shared staves, verses and chords survive
    text = write_abc(score)
    assert "%%score [(P1 P1v2) (P2 P2v2)]" in text and 'V:P1v2 name="Alto"' in text
    assert '"G"' in text and '"C/E"' in text and text.count("w: ") == 3
    [again] = parse_abc(text)
    assert soprano_verses(again.parts[0]) == soprano_verses(upper)
    assert [c.text for c in again.parts[0].chords] == ["G", "D7", "C/E"] and again.parts[0].voice_names[2] == "Alto"


# --------------------------------------------------------------------------- #
# MusicXML
# --------------------------------------------------------------------------- #

LYRIC_XML = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <part-list>
    <part-group type="start" number="1"><group-name>Choir</group-name><group-symbol>bracket</group-symbol></part-group>
    <score-part id="P1"><part-name>Soprano</part-name></score-part>
    <score-part id="P2"><part-name>Tenor</part-name></score-part>
    <part-group type="stop" number="1"/>
    <score-part id="P3"><part-name>Piano</part-name></score-part>
  </part-list>
  <part id="P1"><measure number="1">
    <attributes><divisions>1</divisions><time><beats>3</beats><beat-type>4</beat-type></time>
      <clef><sign>G</sign><line>2</line></clef></attributes>
    <harmony><root><root-step>B</root-step><root-alter>-1</root-alter></root><kind text="m7">minor-seventh</kind>
      <bass><bass-step>F</bass-step></bass></harmony>
    <note><pitch><step>G</step><octave>4</octave></pitch><duration>1</duration>
      <lyric number="1"><syllabic>begin</syllabic><text>Glo</text></lyric>
      <lyric number="2"><syllabic>single</syllabic><text>che</text><elision>&#x203F;</elision><text>a</text></lyric></note>
    <note><pitch><step>A</step><octave>4</octave></pitch><duration>1</duration>
      <lyric number="1"><syllabic>end</syllabic><text>ria</text><extend/></lyric></note>
    <harmony><root><root-step>C</root-step></root><kind>dominant</kind></harmony>
    <note><pitch><step>B</step><octave>4</octave></pitch><duration>1</duration>
      <lyric number="1"><extend type="continue"/></lyric></note>
  </measure></part>
  <part id="P2"><measure number="1">
    <attributes><divisions>1</divisions><clef><sign>G</sign><line>2</line><clef-octave-change>-1</clef-octave-change></clef></attributes>
    <note><pitch><step>D</step><octave>4</octave></pitch><duration>3</duration></note>
  </measure></part>
  <part id="P3"><measure number="1">
    <attributes><divisions>1</divisions><staves>2</staves><clef number="1"><sign>G</sign><line>2</line></clef>
      <clef number="2"><sign>F</sign><line>4</line></clef></attributes>
    <note><pitch><step>B</step><octave>4</octave></pitch><duration>3</duration><voice>1</voice><staff>1</staff></note>
    <backup><duration>3</duration></backup>
    <note><pitch><step>G</step><octave>2</octave></pitch><duration>3</duration><voice>5</voice><staff>2</staff></note>
  </measure></part>
</score-partwise>"""


def test_musicxml_verses_harmony_groups_and_grand_staff():
    score = parse_musicxml(LYRIC_XML.encode())
    soprano, tenor, piano = score.parts
    first, second, third = soprano.notes
    assert first.verses == (Syllable("Glo", "begin"), Syllable(f"che{ELISION}a"))
    assert second.verses == (Syllable("ria", "end", True),) and third.verses == () and first.lyric == "Glo-"
    assert [(c.start, c.text) for c in soprano.chords] == [(0, "Bbm7/F"), (2, "C7")]
    assert tenor.clef == "treble_8" and soprano.clef == "treble"
    assert [(g.first, g.last, g.symbol, g.name) for g in score.groups] == [(0, 1, "bracket", "Choir")]
    assert piano.staves == 2 and [(n.pitches, n.staff, n.voice) for n in piano.notes] == [((43,), 2, 1), ((71,), 1, 1)]
    # written back and read again: the same verses, chords, groups, clefs and staves
    text = write_musicxml(score)
    assert '<lyric number="2"><syllabic>single</syllabic><text>che</text><elision>' in text
    assert "<extend/>" in text and '<kind text="m7">minor-seventh</kind>' in text and "<group-name>Choir" in text
    assert '<clef><sign>G</sign><line>2</line><clef-octave-change>-1</clef-octave-change></clef>' in text
    again = parse_musicxml(text.encode())
    assert [n.verses for n in again.parts[0].notes] == [n.verses for n in soprano.notes]
    assert [c.text for c in again.parts[0].chords] == ["Bbm7/F", "C7"] and again.groups == score.groups
    assert again.parts[2].staves == 2 and [(n.pitches, n.staff) for n in again.parts[2].notes] == [((43,), 2), ((71,), 1)]


# --------------------------------------------------------------------------- #
# JSON score and choir layouts
# --------------------------------------------------------------------------- #

def test_json_verses_shared_staves_clefs_and_chords():
    raw = copy.deepcopy(CHOIR)
    for track, staff in zip(raw["tracks"], ("Women", "Women", "Men", "Men")):
        track["staff"] = staff
    raw["tracks"][2]["clef"] = "treble_8"
    raw["tracks"][3]["chord_symbols"] = [[0, "G"], {"beat": 2, "chord": "Em"}]
    score = from_json(raw)
    women, men = score.parts
    assert women.name == "Women" and women.voice_names == {1: "Soprano", 2: "Alto"}
    assert sorted({n.voice for n in women.notes}) == [1, 2] and men.clef == ""          # tenor and bass clefs differ
    assert soprano_verses(women) == ["Glory to the King of kings, amen we sing",
                                     "Peace on earth and mercy mild, God and sinners"]
    assert [(c.start, c.text) for c in women.chords] == [(0, "G"), (4, "D"), (8, "Em"), (10, "C"), (12, "G")]
    assert [(c.start, c.text) for c in men.chords] == [(0, "G"), (2, "Em")]
    assert to_midi(score).tracks[1].events                                              # still plays
    from engine.formats.midi.score import ScoreError

    bad = copy.deepcopy(CHOIR)
    bad["tracks"][0]["clef"] = "violin"
    bad["chord_symbols"] = [["x", "C"]]
    with pytest.raises(ScoreError) as error:
        from_json(bad)
    assert "clef 'violin' unknown" in str(error.value) and "chord symbol" in str(error.value)


def test_choir_layouts_and_piano_reduction():
    closed = choir(layout="satb-2", piano_reduction=True)
    assert [(p.name, p.clef, p.staves) for p in closed.parts] == [
        ("Soprano/Alto", "treble", 1), ("Tenor/Bass", "bass", 1), ("Piano (reduction)", "", 2)]
    assert [(g.first, g.last, g.symbol) for g in closed.groups] == [(0, 1, "bracket"), (2, 2, "brace")]
    piano = closed.parts[2]
    assert not any(syllables_of(n) for n in piano.notes) and {n.staff for n in piano.notes} == {1, 2}
    open_score = choir(layout="satb-4")
    assert [(p.name, p.clef) for p in open_score.parts] == [("Soprano", "treble"), ("Alto", "treble"),
                                                            ("Tenor", "treble_8"), ("Bass", "bass")]
    from engine.formats.notation.choir import choir_layout, roles_in_name, voice_ranges

    assert roles_in_name("Soprano 1") == ["soprano"] and roles_in_name("Contralto") == ["alto"]
    assert roles_in_name("Tenore/Basso") == ["tenor", "bass"] and roles_in_name("S A T B") == ["soprano", "alto",
                                                                                                  "tenor", "bass"]
    assert roles_in_name("Violin A") == [] and roles_in_name("Mezzo-soprano") == ["mezzo"]
    with pytest.raises(NotationError):
        choir_layout(from_json({"tracks": [{"name": "Flute", "sequence": "C5:1"}]}), "satb-2")
    # ranges, tessitura and notes outside the usual range
    high = choir()
    high.parts[0].notes.append(Note(F(16), F(1), (86,), 1))          # a D6 for the sopranos
    soprano = voice_ranges(high.parts[0])[0]
    assert (soprano.role, soprano.lowest, soprano.highest, soprano.outside) == ("soprano", 67, 86, 1)
    assert soprano.tessitura[0] >= 67 and soprano.tessitura[1] <= 74


def test_description_lists_voices_verses_chords_and_layout():
    score = choir(layout="satb-2", piano_reduction=True)
    text = describe_score(score)
    assert "Voices (range, tessitura = where most of the notes lie):" in text
    assert "  - Soprano: range G4-D5, tessitura G4-D5, 11 notes (within the usual soprano range C4-A5)" in text
    assert "  - Bass: range G2-G3" in text and "Piano (reduction) (voice" not in text
    assert "Lyrics: Soprano 2 verses; Alto 1 verse" in text
    assert "Soprano, verse 2: Peace on earth and mercy mild, God and sinners" in text
    assert "Chord symbols over Soprano/Alto (5): G D Em C G" in text
    assert "Layout: bracket 'Choir' over Soprano/Alto, Tenor/Bass (2 staves)" in text
    assert short_description([score]).endswith("with lyrics (2 verses), chord symbols")
    # an instrumental score keeps its old description (no voice lines)
    plain = from_json({"tracks": [{"name": "Piano", "sequence": "C4:1 E4:1"}, {"name": "Flute", "sequence": "G5:2"}]})
    assert "Voices (" not in describe_score(plain) and "Lyrics" not in describe_score(plain)


# --------------------------------------------------------------------------- #
# LilyPond
# --------------------------------------------------------------------------- #

def test_lilypond_source_has_verses_choir_staves_and_chord_names():
    from engine.formats.notation.lilypond import note_name, write_lilypond

    assert [note_name(p) for p in (60, 61, 48, 72, 47)] == ["c'", "cis'", "c", "c''", "b,"]
    assert note_name(63, -3) == "es'" and note_name(70, -1) == "bes'"
    closed = write_lilypond(choir(layout="satb-2", piano_reduction=True))
    assert "\\new ChoirStaff <<" in closed and "\\new PianoStaff" in closed and "\\chordmode" in closed
    assert '\\new Lyrics \\lyricsto "A1"' in closed and '"Glo" -- "ry"' in closed and '"sing" __' in closed
    assert '\\set stanza = "2."' in closed and "\\voiceTwo" in closed and "e2:m" in closed
    open_score = write_lilypond(choir(layout="satb-4"))
    assert "\\addlyrics" in open_score and '\\clef "treble_8"' in open_score


@pytest.mark.skipif(LILYPOND is None, reason="LilyPond not installed here")
@pytest.mark.parametrize("layout", ["satb-2", "satb-4"])
def test_real_lilypond_compiles_the_choir(tmp_path, layout):
    from engine.formats.notation.lilypond import write_lilypond

    source = tmp_path / "choir.ly"
    source.write_text(write_lilypond(choir(layout=layout, piano_reduction=True)))
    result = subprocess.run([LILYPOND, "-s", "--pdf", "-o", str(tmp_path / "choir"), str(source)],
                            capture_output=True, text=True, timeout=240)
    assert result.returncode == 0, result.stderr[-2000:]
    assert (tmp_path / "choir.pdf").read_bytes()[:4] == b"%PDF"


# --------------------------------------------------------------------------- #
# MEI
# --------------------------------------------------------------------------- #

def test_mei_written_and_read_back():
    from engine.formats.notation.mei import parse_mei, write_mei

    raw = copy.deepcopy(CHOIR)
    raw["tracks"][0]["sequence"] = "B4:1 B4:0.5 C#5:0.5 A4:1 G4:1 A4:2 D5:2 B4:1/3 C5:1/3 B4:1/3 C5:1 B4:1 A4:1 G4:4"
    raw.update(layout="satb-2", piano_reduction=True)
    score = from_json(raw)
    text = write_mei(score)
    assert 'meiversion="5.0"' in text and '<staffGrp symbol="bracket" bar.thru="true"><label>Choir</label>' in text
    assert '<tuplet num="3" numbase="2">' in text and 'accid="s"' in text and 'accid.ges="s"' in text
    assert '<syl wordpos="i" con="d">Glo</syl>' in text and '<harm staff="1" tstamp="1">G</harm>' in text
    again = parse_mei(text.encode())
    assert (again.title, again.composer) == ("Evening Hymn", "A. Choirmaster")
    assert [p.name for p in again.parts] == ["Soprano/Alto", "Tenor/Bass", "Piano (reduction)"]
    assert again.parts[2].staves == 2 and again.parts[0].program == 52
    assert [(n.start, n.pitches) for n in again.parts[0].notes if n.voice == 1][:4] == [
        (0, (71,)), (1, (71,)), (F(3, 2), (73,)), (2, (69,))]
    assert soprano_verses(again.parts[0]) == soprano_verses(score.parts[0])
    assert [c.text for c in again.parts[0].chords] == ["G", "D", "Em", "C", "G"]
    assert again.measures[0].tempos == [(0, 80.0)] and [(g.first, g.last) for g in again.groups] == [(0, 1)]


MEI5 = """<?xml version="1.0" encoding="UTF-8"?>
<mei xmlns="http://www.music-encoding.org/ns/mei" meiversion="5.0">
 <meiHead><fileDesc><titleStmt><title>Ave</title><composer>Anon.</composer></titleStmt></fileDesc></meiHead>
 <music><body><mdiv><score>
  <scoreDef><keySig sig="1f"/><meterSig count="2" unit="4"/>
   <staffGrp><staffDef n="1" lines="5"><label>Cantus</label><clef shape="G" line="2"/></staffDef></staffGrp>
  </scoreDef>
  <section>
   <measure n="1" left="rptstart">
    <staff n="1"><layer n="1">
     <beam><note pname="b" oct="4" dur="8"><verse n="1"><syl wordpos="i" con="d">A</syl></verse></note>
       <note pname="b" oct="4" dur="8" accid="n"><verse n="1"><syl wordpos="t">ve</syl></verse></note></beam>
     <note pname="b" oct="4" dur="4" tie="i"><verse n="1"><syl con="b">o</syl><syl con="u">et</syl></verse></note>
    </layer></staff>
   </measure>
   <ending n="1"><measure n="2" right="rptend"><staff n="1"><layer n="1">
     <note pname="b" oct="4" dur="4" tie="t" accid.ges="n"/><note pname="e" oct="5" dur="4" grace="acc"/><rest dur="4"/>
   </layer></staff></measure></ending>
   <measure n="3" right="end"><staff n="1"><layer n="1"><note pname="f" oct="4" dur="2"/></layer></staff></measure>
  </section>
 </score></mdiv></body></music>
</mei>"""


def test_mei_hand_written_file(tmp_path):
    path = tmp_path / "ave.mei"
    path.write_text(MEI5)
    [score] = read_scores(path)
    part = score.parts[0]
    assert (score.title, score.composer, part.name, score.measures[0].key) == ("Ave", "Anon.", "Cantus", (-1, False))
    assert [(n.start, n.pitches, n.ties) for n in part.notes] == [
        (0, (70,), ()), (F(1, 2), (71,), ()), (1, (71,), (71,)), (2, (71,), ()), (4, (65,), ())]
    assert part.notes[2].verses == (Syllable(f"o{ELISION}et", "single", True),)
    assert soprano_verses(part) == ["Ave o et"]
    assert score.measures[0].repeat_start and score.measures[1].repeat_end == 2 and score.measures[1].endings == (1,)
    xml = tmp_path / "ave.xml"
    xml.write_text(MEI5)
    assert is_score_file(xml) and read_scores(xml)[0].title == "Ave"
    unsafe = tmp_path / "bomb.mei"
    unsafe.write_text('<?xml version="1.0"?><!DOCTYPE mei [<!ENTITY a "aaaa">]><mei xmlns="http://www.music-encoding.org/ns/mei">&a;</mei>')
    with pytest.raises(NotationError):
        read_scores(unsafe)


# --------------------------------------------------------------------------- #
# Humdrum **kern
# --------------------------------------------------------------------------- #

def test_kern_written_and_read_back():
    from engine.formats.notation.kern import parse_kern, write_kern

    raw = copy.deepcopy(CHOIR)
    raw["key"] = "F"
    raw["tracks"][0]["sequence"] = "B4:1 B4:0.5 C#5:0.5 A4:1 G4:1 A4:2 D5:2 B4:1/3 C5:1/3 B4:1/3 C5:1 B4:1 A4:1 G4:4"
    raw.update(layout="satb-2", piano_reduction=True)
    score = from_json(raw)
    text = write_kern(score)
    assert text.startswith("!!!OTL: Evening Hymn\n!!!COM: A. Choirmaster\n!!!system-decoration: [s1,s2],{s3,s4}")
    assert "*k[b-]" in text and "*M4/4" in text and "*MM80" in text and "12b" in text and "Glo-" in text and "-ry" in text
    again = parse_kern(text)
    assert [p.name for p in again.parts] == ["Soprano/Alto", "Tenor/Bass", "Piano (reduction)"]
    assert again.parts[2].staves == 2 and [(g.first, g.last, g.symbol) for g in again.groups] == [(0, 1, "bracket")]
    assert [(n.start, n.pitches) for n in again.parts[0].notes if n.voice == 1] == \
        [(n.start, n.pitches) for n in score.parts[0].notes if n.voice == 1]
    assert soprano_verses(again.parts[0]) == soprano_verses(score.parts[0])
    assert soprano_verses(again.parts[0], 2) == soprano_verses(score.parts[0], 2)


KERN = """!!!OTL: Chorale
!!!COM: J. S. Bach
**kern\t**kern\t**text
*staff2\t*staff1\t*staff1
*I"Bass\t*I"Soprano\t*
*clefF4\t*clefG2\t*
*k[f#]\t*k[f#]\t*
*G:\t*G:\t*
*M3/4\t*M3/4\t*
*MM90\t*MM90\t*
4G\t4g\tGlo-
=1\t=1\t=1
*\t*^\t*
4G\t[4b\t4g\t-ri-
4D\t8b]\t4f#\t-a
.\t8cc\t.\t.
4E\t12dd\t4g\tin
.\t12cc\t.\t.
.\t12b\t.\t.
*\t*v\t*v\t*
=2:|!\t=2:|!\t=2:|!
2.GG\t2.g\tex-
==\t==\t==
*-\t*-\t*-
"""


def test_kern_hand_written_with_a_spine_split(tmp_path):
    path = tmp_path / "chorale.krn"
    path.write_text(KERN)
    [score] = read_scores(path)
    soprano, bass = score.parts
    assert (score.title, score.composer, soprano.name, bass.name) == ("Chorale", "J. S. Bach", "Soprano", "Bass")
    assert score.measures[0].length == 1 and score.measures[0].key == (1, False) and score.measures[0].tempos == [(0, 90.0)]
    assert score.measures[1].repeat_end == 2 and len(score.measures) == 3
    upper = [(n.start, n.duration, n.pitches, n.ties) for n in soprano.notes if n.voice == 1]
    assert upper == [(0, 1, (67,), ()), (1, 1, (71,), (71,)), (2, F(1, 2), (71,), ()), (F(5, 2), F(1, 2), (72,), ()),
                     (3, F(1, 3), (74,), ()), (F(10, 3), F(1, 3), (72,), ()), (F(11, 3), F(1, 3), (71,), ()),
                     (4, 3, (67,), ())]
    assert [n.pitches for n in soprano.notes if n.voice == 2] == [(67,), (66,), (67,)]
    assert soprano_verses(soprano) == ["Gloria in ex"]
    assert bass.clef == "bass" and bass.notes[-1].pitches == (43,)


# --------------------------------------------------------------------------- #
# Capella and NoteWorthy
# --------------------------------------------------------------------------- #

CAPX = """<?xml version="1.0" encoding="UTF-8"?>
<score xmlns="http://www.capella.de/CapXML/2.0" version="2.0">
 <info><title>Kyrie</title><composer>Anon</composer></info>
 <layout>
  <staves>
   <staffLayout description="Soprano"><sound instr="52"/></staffLayout>
   <staffLayout description="Bass"/>
  </staves>
  <brackets><bracket from="0" to="1" curly="false"/></brackets>
 </layout>
 <systems>
  <system><staves>
    <staff layout="Soprano"><voices><voice><noteObjects>
      <clefSign clef="treble"/><keySign fifths="1"/><timeSign time="3/4"/>
      <chord><duration base="1/4"/><lyric><verse i="0" hyphen="true">Ky</verse><verse i="1">Chri</verse></lyric><heads><head pitch="G4"/></heads></chord>
      <chord><duration base="1/4"/><lyric><verse i="0" hyphen="true">ri</verse></lyric><heads><head pitch="F4"><alter step="1"/></head></heads></chord>
      <chord><duration base="1/4"/><lyric><verse i="0">e</verse></lyric><heads><head pitch="G4"><tie begin="true"/></head></heads></chord>
      <barline type="single"/>
    </noteObjects></voice></voices></staff>
    <staff layout="Bass"><voices><voice><noteObjects>
      <clefSign clef="bass"/>
      <chord><duration base="1/2" dots="1"/><heads><head pitch="G2"/><head pitch="D3"/></heads></chord>
    </noteObjects></voice></voices></staff>
  </staves></system>
  <system><staves>
    <staff layout="Soprano"><voices><voice><noteObjects>
      <chord><duration base="1/8"><tuplet count="3"/></duration><heads><head pitch="G4"><tie end="true"/></head></heads></chord>
      <chord><duration base="1/8"><tuplet count="3"/></duration><heads><head pitch="A4"/></heads></chord>
      <chord><duration base="1/8"><tuplet count="3"/></duration><heads><head pitch="B4"/></heads></chord>
      <rest><duration base="1/2"/></rest>
      <barline type="repEnd"/>
    </noteObjects></voice></voices></staff>
    <staff layout="Bass"><voices><voice><noteObjects>
      <chord><duration base="1/2" dots="1"/><heads><head pitch="G2"/></heads></chord>
    </noteObjects></voice></voices></staff>
  </staves></system>
 </systems>
</score>"""


def test_capella_capx_read(tmp_path):
    path = tmp_path / "kyrie.capx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("score.xml", CAPX)
    [score] = read_scores(path)
    soprano, bass = score.parts
    assert (score.title, score.composer, score.source_format) == ("Kyrie", "Anon", "Capella")
    assert soprano.program == 52 and bass.clef == "bass" and score.measures[0].time == (3, 4)
    assert [(g.first, g.last, g.symbol) for g in score.groups] == [(0, 1, "bracket")]
    assert [(n.start, n.pitches, n.ties) for n in soprano.notes] == [
        (0, (67,), ()), (1, (66,), ()), (2, (67,), (67,)), (3, (67,), ()), (F(10, 3), (69,), ()), (F(11, 3), (71,), ())]
    assert soprano.notes[0].verses == (Syllable("Ky", "begin"), Syllable("Chri"))
    assert [s.syllabic for s in (n.verses[0] for n in soprano.notes[:3])] == ["begin", "middle", "end"]
    assert len(score.measures) == 2 and score.measures[1].repeat_end == 2
    broken = tmp_path / "broken.capx"
    broken.write_bytes(b"not a zip")
    with pytest.raises(NotationError):
        read_scores(broken)


def test_noteworthy_written_and_read_back():
    from engine.formats.notation.noteworthy import parse_nwctxt, write_nwctxt

    raw = copy.deepcopy(CHOIR)
    raw["key"] = "F"
    raw["tracks"][0]["sequence"] = "B4:1 B4:0.5 C#5:0.5 A4:1 G4:1 A4:2 D5:2 B4:1/3 C5:1/3 B4:1/3 C5:1 B4:1 A4:1 G4:4"
    raw.update(layout="satb-2", piano_reduction=True)
    score = from_json(raw)
    text = write_nwctxt(score)
    assert text.startswith("!NoteWorthyComposer(2.75)") and text.rstrip().endswith("!NoteWorthyComposer-End")
    assert "|Note|Dur:8th,Triplet=First|Pos:n0" in text and "|Key|Signature:Bb" in text and "Layer:Y" in text
    assert '|Lyric2|Text:"Peace on earth and mer-cy mild, God and sin-ners' in text
    again = parse_nwctxt(text)
    assert [p.name for p in again.parts] == ["Soprano/Alto", "Tenor/Bass", "Piano (reduction)"]
    assert again.parts[0].voice_names == {1: "Soprano", 2: "Alto"} and again.parts[2].staves == 2
    assert [(n.start, n.pitches) for n in again.parts[0].notes if n.voice == 1] == \
        [(n.start, n.pitches) for n in score.parts[0].notes if n.voice == 1]
    assert soprano_verses(again.parts[0]) == soprano_verses(score.parts[0])
    assert [(g.first, g.last, g.symbol) for g in again.groups] == [(0, 1, "bracket")]


NWC = """!NoteWorthyComposer(2.75)
|SongInfo|Title:"Round"|Author:"Trad."
|AddStaff|Name:"Alto"|Group:"Choir"
|StaffProperties|EndingBar:Section Close|Visible:Y|Layer:Y
|Lyrics|Placement:Bottom|Align:Standard Rules|Offset:0
|Lyric1|Text:"la la"
|Clef|Type:Treble
|TimeSig|Signature:3/4
|Note|Dur:Half,Dotted|Pos:-4
|Bar
|Note|Dur:Half,Dotted|Pos:-3
|Bar|Style:SectionClose
|AddStaff|Name:"Soprano"|Group:"Choir"
|StaffProperties|EndingBar:Section Close|Visible:Y|BracketWithNext:Y
|StaffInstrument|Name:"Choir Aahs"|Patch:52|Trans:0
|Lyrics|Placement:Bottom|Align:Standard Rules|Offset:0
|Lyric1|Text:"Row, row your boat_ gent-ly"
|Clef|Type:Treble
|Key|Signature:F#|Tonic:G
|TimeSig|Signature:3/4
|Tempo|Tempo:60|Base:Quarter Dotted
|Note|Dur:4th|Pos:-1
|Note|Dur:4th,Slur|Pos:#-1^
|Note|Dur:4th|Pos:-1
|Bar|Style:MasterRepeatOpen
|Note|Dur:8th,Triplet=First|Pos:0
|Note|Dur:8th,Triplet|Pos:1
|Note|Dur:8th,Triplet=End|Pos:n-1
|Chord|Dur:4th|Pos:-3,-1
|Rest|Dur:4th
|Bar|Style:MasterRepeatClose
|Rest|Dur:Whole
|Bar
|AddStaff|Name:"Bass"|Group:"Choir"
|Clef|Type:Bass|OctaveShift:Octave Down
|TimeSig|Signature:3/4
|Note|Dur:Half,Dotted|Pos:0
!NoteWorthyComposer-End
"""


def test_noteworthy_hand_written_file(tmp_path):
    path = tmp_path / "round.nwctxt"
    path.write_text(NWC)
    [score] = read_scores(path)
    upper, bass = score.parts
    assert (score.title, score.composer) == ("Round", "Trad.") and upper.name == "Soprano/Alto"
    assert upper.voice_names == {1: "Soprano", 2: "Alto"} and upper.program == 52
    assert [(g.first, g.last) for g in score.groups] == [(0, 1)]
    soprano = [(n.start, n.duration, n.pitches, n.ties) for n in upper.notes if n.voice == 1]
    # Pos 0 = the middle line (B4 in the treble clef); the sharp of a bar lasts until the bar line
    assert soprano == [(0, 1, (69,), ()), (1, 1, (70,), (70,)), (2, 1, (70,), ()),
                       (3, F(1, 3), (71,), ()), (F(10, 3), F(1, 3), (72,), ()), (F(11, 3), F(1, 3), (69,), ()),
                       (4, 1, (66, 69), ())]
    assert [n.pitches for n in upper.notes if n.voice == 2] == [(64,), (65,)]
    # the tied (and slurred-into) note takes no syllable; "_" holds "boat" over the next note
    assert soprano_verses(upper) == ["Row, row your boat gent"]
    sung = [s for _, s in verses_of_part(upper, 1)[0]]
    assert sung[2] is None and sung[3].text == "your" and sung[4].extend and sung[5] is None
    assert score.measures[1].repeat_start and score.measures[1].repeat_end == 2
    assert score.measures[2].length == 3                     # a whole rest at the start of a 3/4 bar fills it
    assert score.measures[0].tempos == [(0, 90.0)] and bass.clef == "bass" and bass.notes[0].pitches == (38,)


def test_detection_of_the_new_formats(tmp_path):
    for name in ("a.mei", "a.krn", "a.capx", "a.nwctxt", "A.MEI"):
        assert is_score_file(tmp_path / name)
    other = tmp_path / "data.xml"
    other.write_text("<root/>")
    assert not is_score_file(other)
    empty = tmp_path / "empty.krn"
    empty.write_text("!! nothing\n")
    with pytest.raises(NotationError):
        read_scores(empty)
    not_nwc = tmp_path / "x.nwctxt"
    not_nwc.write_text("hello")
    with pytest.raises(NotationError):
        read_scores(not_nwc)
