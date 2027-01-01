"""Regression tests of the notation defects found by the review of 2026-10-29."""

from fractions import Fraction as F

import pytest

from engine.formats.notation import read_scores
from engine.formats.notation.abc import parse_abc
from engine.formats.notation.convert import MAX_MIDI_MEASURES, measures_for
from engine.formats.notation.lyrics import parse_verse, verse_text
from engine.formats.notation.mei import parse_mei
from engine.formats.notation.model import Measure, NotationError, Note, Part, Score, Syllable
from engine.formats.notation.noteworthy import parse_nwctxt, write_nwctxt


def test_measures_for_is_capped():
    with pytest.raises(NotationError, match="too long"):
        measures_for(F(4 * (MAX_MIDI_MEASURES + 1)), (4, 4), None, [])
    assert len(measures_for(F(8), (4, 4), None, [])) == 2


def test_tablature_json_far_note_is_a_tab_error():
    from engine.formats.musician_files import tab
    from engine.formats.musician_files.tabfile import TabError

    with pytest.raises(TabError, match="too long"):
        tab.from_json({"tracks": [{"notes": [{"start": 1e8, "duration": 1, "string": 1, "fret": 0}]}]})


def test_musicxml_step_of_two_letters_is_no_pitch(tmp_path):
    path = tmp_path / "bad.musicxml"
    path.write_text('<?xml version="1.0"?><score-partwise><part-list><score-part id="P1"><part-name>x</part-name>'
                    '</score-part></part-list><part id="P1"><measure number="1"><attributes><divisions>1</divisions>'
                    '</attributes><note><pitch><step>CD</step><octave>4</octave></pitch><duration>1</duration></note>'
                    '</measure></part></score-partwise>')
    assert read_scores(path)[0].parts[0].notes == []


def test_huge_tempos_are_ignored(tmp_path):
    nwc = tmp_path / "t.nwctxt"
    nwc.write_text('!NoteWorthyComposer(2.75)\n|AddStaff|Name:"A"\n|Tempo|Tempo:' + "9" * 400
                   + "\n|Note|Dur:4th|Pos:0\n!NoteWorthyComposer-End\n")
    assert read_scores(nwc)[0].measures[0].tempos == []
    for abc in ("X:1\nT:t\nQ:1/4=" + "9" * 400 + "\nK:C\nCDEF|\n",
                "X:1\nT:t\nK:C\nCDEF|[Q:1/4=" + "9" * 400 + "]CDEF|\n",
                "X:1\nT:t\nQ:1/0=120\nK:C\nCDEF|\n"):
        assert parse_abc(abc)[0].parts[0].notes


def test_abc_damaged_tune_does_not_drop_the_later_ones():
    abc = "X:1\nT:a\nK:C\nCDEF|\n\nX:2\nT:b\nK:C\nC" + "9" * 5 + "|\n\nX:3\nT:c\nK:C\nGABc|\n"
    scores = parse_abc(abc)
    assert [s.title for s in scores] == ["a", "c"]
    assert "tune 2 skipped" in scores[0].warnings[-1] and "note limit" not in " ".join(scores[0].warnings)


def test_abc_huge_numbers_are_a_notation_error():
    with pytest.raises(NotationError):
        parse_abc("X:1\nT:t\nK:C\nC" + "9" * 5000 + "|\n")


def _score(notes):
    return Score("t", parts=[Part("P", notes=notes)], measures=[Measure("1", F(0), F(4), (4, 4))])


def test_noteworthy_refuses_what_it_cannot_show():
    quintuplets = [Note(F(i, 5), F(1, 5), (60,)) for i in range(5)] + [Note(F(1 + i), F(1), (62,)) for i in range(3)]
    with pytest.raises(NotationError, match="NoteWorthy"):
        write_nwctxt(_score(quintuplets))
    with pytest.raises(NotationError, match="NoteWorthy"):
        write_nwctxt(_score([Note(F(0), F(1, 32), (60,)), Note(F(1, 32), F(4) - F(1, 32), (62,))]))
    triplets = [Note(F(i, 3), F(1, 3), (60,)) for i in range(3)] + [Note(F(1 + i), F(1), (62,)) for i in range(3)]
    back = parse_nwctxt(write_nwctxt(_score(triplets)))
    assert [n.duration for n in back.parts[0].notes] == [F(1, 3)] * 3 + [F(1)] * 3


def test_noteworthy_repeat_count_is_read_back():
    text = ('!NoteWorthyComposer(2.75)\n|AddStaff|Name:"A"\n|Note|Dur:Whole|Pos:0\n'
            "|Bar|Style:MasterRepeatClose|Repeat:3\n|Note|Dur:Whole|Pos:0\n!NoteWorthyComposer-End\n")
    assert parse_nwctxt(text).measures[0].repeat_end == 3


def test_verse_with_an_escaped_hyphen_keeps_its_syllables():
    verse = [Syllable("well-"), Syllable("done"), Syllable("x")]
    assert [s.text for s in parse_verse(verse_text(verse))] == ["well-", "done", "x"]
    split = [Syllable("hel", "begin"), Syllable("lo", "end")]
    assert verse_text(split) == "hel-lo"


def test_mei_multirest_and_fractional_tempo():
    mei = b'''<mei xmlns="http://www.music-encoding.org/ns/mei"><music><body><mdiv><score>
<scoreDef meter.count="4" meter.unit="4"><staffGrp><staffDef n="1" lines="5"/></staffGrp></scoreDef>
<section><measure n="1"><staff n="1"><layer n="1"><multiRest num="8"/></layer></staff>
<tempo tstamp="1" midi.bpm="92.5"/></measure>
<measure n="9"><staff n="1"><layer n="1"><note pname="c" oct="4" dur="1"/></layer></staff></measure></section>
</score></mdiv></body></music></mei>'''
    score = parse_mei(mei)
    assert len(score.measures) == 9 and score.parts[0].notes[0].start == 32
    assert score.measures[0].tempos == [(F(0), 92.5)]
