"""
Sheet-music readers and writers against hostile or odd input (code review): each case hung, exhausted the memory,
crashed with an uncaught error or wrote a broken file before its fix.

  - numbers: "1e999999999" (Fraction would build a billion-digit integer), "inf" (int(float()) OverflowError),
    a dots count of a billion;
  - bounds: measures lasting 1e300 quarter notes, thousands of voices / staves, Humdrum spine splits, the notes of
    a repeated measure played 100,000 times, the notes of all the tunes of an ABC collection;
  - linear time: ABC tune splitting, repeat signs at bar lines, chord symbols per measure in the writers;
  - writers: control characters and line breaks in titles, an absurdly long note in NoteWorthy.
"""

from __future__ import annotations

import time
from fractions import Fraction
from xml.etree import ElementTree

import pytest

from engine.formats.notation.model import (
    ChordSymbol, Measure, NotationError, Note, Part, Score, parse_fraction, parse_int, performed,
)

HEAD = ('<?xml version="1.0"?><score-partwise version="4.0"><part-list><score-part id="P1"><part-name>A</part-name>'
        '</score-part></part-list><part id="P1">')
TAIL = "</part></score-partwise>"


def musicxml(measures: str) -> bytes:
    return (HEAD + measures + TAIL).encode()


def test_number_parsing_refuses_absurd_text_quickly():
    started = time.monotonic()
    assert parse_fraction("1e999999999") is None and parse_fraction("inf") is None and parse_fraction("nan") is None
    assert parse_fraction("3/4") == Fraction(3, 4) and parse_fraction(" 0.75 ") == Fraction(3, 4)
    assert parse_fraction("1.5e2") == 150 and parse_fraction("1/0") is None and parse_fraction("x" * 100) is None
    assert parse_int("inf", 7) == 7 and parse_int("nan", 7) == 7 and parse_int("3.9") == 3 and parse_int(None, 2) == 2
    assert time.monotonic() - started < 1


def test_musicxml_with_infinite_and_huge_numbers_reads_or_refuses_cleanly():
    from engine.formats.notation.musicxml import parse_musicxml

    data = musicxml('<measure number="1"><attributes><divisions>inf</divisions></attributes>'
                    '<direction><sound tempo="1e999999999"/></direction>'
                    '<note><pitch><step>C</step><alter>inf</alter><octave>4</octave></pitch><duration>1</duration></note>'
                    '<note><pitch><step>D</step><octave>inf</octave></pitch><duration>inf</duration></note>'
                    '<harmony><root><root-step>C</root-step><root-alter>99999999</root-alter></root><kind>major</kind>'
                    '</harmony></measure>')
    started = time.monotonic()
    score = parse_musicxml(data)
    assert time.monotonic() - started < 2
    assert [n.pitches for n in score.parts[0].notes] == [(60,)]
    assert score.parts[0].chords[0].text == "C###"                       # the alteration clamped to a triple sharp
    with pytest.raises(NotationError, match="quarter notes"):
        parse_musicxml(musicxml('<measure number="1"><forward><duration>1e300</duration></forward></measure>'))


def test_musescore_dots_and_lengths_from_a_hostile_file():
    from engine.formats.notation.musescore import parse_musescore

    data = (b'<museScore version="3.02"><Score><Part><Staff id="1"/><trackName>P</trackName></Part><Staff id="1">'
            b'<Measure len="1e999999999"><voice><Chord><dots>1000000000</dots><durationType>quarter</durationType>'
            b'<Note><pitch>60</pitch></Note></Chord><Chord><dots>-3</dots><durationType>quarter</durationType>'
            b'<Note><pitch>62</pitch></Note></Chord></voice></Measure></Staff></Score></museScore>')
    started = time.monotonic()
    score = parse_musescore(data)
    assert time.monotonic() - started < 2
    assert [n.duration for n in score.parts[0].notes] == [Fraction(31, 16), Fraction(1)]    # 4 dots at most, none


def test_mei_tstamp_and_tempo_with_exponents():
    from engine.formats.notation.mei import parse_mei

    data = (b'<mei xmlns="http://www.music-encoding.org/ns/mei" meiversion="5.0"><music><body><mdiv><score>'
            b'<scoreDef meter.count="4" meter.unit="4"><staffGrp><staffDef n="1" lines="5"/></staffGrp></scoreDef>'
            b'<section><measure n="1"><staff n="1"><layer n="1"><note pname="c" oct="4" dur="4"/></layer></staff>'
            b'<tempo tstamp="1e999999999" mm="1e999999999"/><harm tstamp="1e999999999">C</harm></measure>'
            b'</section></score></mdiv></body></music></mei>')
    started = time.monotonic()
    score = parse_mei(data)
    assert time.monotonic() - started < 2 and score.note_count == 1


def test_abc_split_is_linear_and_voices_are_bounded():
    from engine.formats.notation.abc import parse_abc, split_tunes

    text = "X:1\nT:t\n" + "abc\n\n" * 200_000                         # blank lines, no K: line yet
    started = time.monotonic()
    assert len(split_tunes(text)) == 1
    assert time.monotonic() - started < 5
    voices = "X:1\nK:C\n" + "".join(f"V:v{i}\nC\n" for i in range(1100))
    with pytest.raises(NotationError, match="too many parts"):
        parse_abc(voices)


def test_abc_collection_shares_the_note_limit():
    from engine.formats.notation.abc import parse_abc

    tunes = "".join(f"X:{n}\nT:Tune {n}\nK:C\nCDEF|GABc|\n\n" for n in range(1, 11))     # 8 notes each
    scores = parse_abc(tunes, max_notes=30)
    assert len(scores) == 3 and "only the first 3 of 10 tunes" in scores[-1].warnings[-1]
    with pytest.raises(NotationError, match="too many notes"):
        parse_abc("X:1\nK:C\n" + "C" * 100 + "\n", max_notes=30)


def test_abc_writer_keeps_header_values_on_one_line():
    from engine.formats.notation.abc import write_abc

    score = Score("Title\nK:G\nT:injected", "Me\nX:2", parts=[Part("Voice\n1", notes=[
        Note(Fraction(0), Fraction(1), (60,))])], measures=[Measure("1", length=Fraction(4))])
    text = write_abc(score)
    assert "T:Title K:G T:injected\n" in text and "C:Me X:2\n" in text and text.count("\nK:") == 1


def test_kern_spine_splits_and_skipped_lines_are_bounded():
    from engine.formats.notation.kern import parse_kern

    lines = ["**kern"] + ["*^\t" * (2 ** k - 1) + "*^" for k in range(8)]
    with pytest.raises(NotationError, match="spines"):
        parse_kern("\n".join(lines) + "\n")
    text = "**kern\n4c\n" + "4c\t4d\n" * 5000 + "*-\n"
    score = parse_kern(text)
    assert len(score.warnings) == 2 and "5000 lines" in score.warnings[1]


def test_kern_dots_and_zeros_are_bounded():
    from engine.formats.notation.kern import _duration

    assert _duration("4" + "." * 100000 + "c") == Fraction(31, 16)
    assert _duration("0" * 50 + "c") == Fraction(64)


def test_repeats_cannot_multiply_the_played_notes_without_bound():
    notes = [Note(Fraction(i, 16), Fraction(1, 16), (60 + i % 12,)) for i in range(64)]
    measure = Measure("1", length=Fraction(4), repeat_start=True, repeat_end=10 ** 9)
    score = Score(parts=[Part("P", notes=notes)], measures=[measure])
    started = time.monotonic()
    with pytest.raises(NotationError, match="repeats"):
        performed(score)
    assert time.monotonic() - started < 10


def test_xml_writers_drop_forbidden_characters():
    from engine.formats.notation.mei import write_mei
    from engine.formats.notation.musicxml import write_musicxml

    score = Score("Bad\x01title\x0c", "Com\x1fposer", parts=[Part("P\x02", notes=[Note(Fraction(0), Fraction(4), (60,))],
                                                                    chords=[ChordSymbol(Fraction(0), "C")])],
                  measures=[Measure("1", length=Fraction(4))])
    for text in (write_musicxml(score), write_mei(score)):
        root = ElementTree.fromstring(text.encode("utf-8"))
        assert "Badtitle" in ElementTree.tostring(root, encoding="unicode")


def test_noteworthy_writer_refuses_an_absurd_note_and_quotes_line_breaks():
    from engine.formats.notation.noteworthy import _quote, write_nwctxt

    score = Score(parts=[Part("P", notes=[Note(Fraction(0), Fraction(10 ** 12), (60,))])],
                  measures=[Measure("1", length=Fraction(4))])
    started = time.monotonic()
    with pytest.raises(NotationError, match="too long"):
        write_nwctxt(score)
    assert time.monotonic() - started < 2
    assert "\n" not in _quote("a\nb\rc d") and "\r" not in _quote("a\rb")
