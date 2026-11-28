"""
Musicians' files against hostile or odd input (code review): each case crashed, hung, leaked or exhausted memory.

  - ChordPro: a capo of "inf", thousands of blank lines around a section (trimmed in linear time);
  - JSON tablature: numbers such as "1e999999999" and Infinity;
  - songbook PDF (Pillow fallback): pages appended to the file in batches, never all held in memory;
  - DAW projects: network media paths never probed (an SMB connection on Windows), infinite numbers, Hydrogen
    timeline tags in linear time, Ardour positions too large for a float, Audacity data fields kept bounded.
"""

from __future__ import annotations

import struct
import time
from pathlib import Path

import pytest


def test_chordpro_capo_infinite_and_blank_lines_trimmed():
    from engine.formats.musician_files.chordpro import parse_songbook

    song = parse_songbook("{title: T}\n{capo: inf}\n{start_of_verse}\n" + "\n" * 40_000 + "[C]la\n\n\n{end_of_verse}\n")[0]
    assert song.capo == 0
    verse = next(s for s in song.sections if s.kind == "verse")
    assert [line.kind for line in verse.lines] == ["lyrics"]


@pytest.mark.parametrize("value", ["1e999999999", float("inf"), float("nan"), "abc", True])
def test_json_tablature_refuses_absurd_numbers(value):
    from engine.formats.musician_files.tab import from_json
    from engine.formats.musician_files.tabfile import TabError

    started = time.monotonic()
    with pytest.raises(TabError):
        from_json({"tracks": [{"notes": [{"start": value, "duration": 1, "string": 1, "fret": 0}]}]})
    assert time.monotonic() - started < 1


def test_json_tablature_capo_must_be_a_number():
    from engine.formats.musician_files.tab import from_json
    from engine.formats.musician_files.tabfile import TabError

    with pytest.raises(TabError, match="capo"):
        from_json({"tracks": [{"capo": "high", "notes": [{"start": 0, "duration": 1, "string": 1, "fret": 0}]}]})


def test_pillow_songbook_appends_pages_in_batches(tmp_path, monkeypatch):
    from pypdf import PdfReader

    from engine.formats.musician_files import songbook
    from engine.formats.musician_files.chordpro import parse_songbook

    monkeypatch.setattr(songbook, "PAGES_IN_MEMORY", 2)
    songs = parse_songbook("\n{new_song}\n".join(f"{{title: Song {n}}}\n[C]la la [G]la" for n in range(7)))
    target = songbook.pillow_pdf(songs, [None] * len(songs), tmp_path / "book.pdf", dpi=40)
    assert len(PdfReader(str(target)).pages) == 7


@pytest.mark.parametrize("raw", ["\\\\attacker\\share\\kick.wav", "//attacker/share/kick.wav", "smb://host/kick.wav",
                                 "http://host/kick.wav"])
def test_network_media_paths_are_never_probed(tmp_path, monkeypatch, raw):
    from engine.formats.musician_files.daw import resolve_media

    def refuse(self):
        raise AssertionError(f"probed {self}")

    monkeypatch.setattr(Path, "is_file", refuse)
    assert resolve_media(tmp_path, raw).status == "network"


def test_reaper_with_infinite_numbers_is_described(tmp_path):
    from engine.formats.musician_files.daw import describe_project, read_project

    path = tmp_path / "inf.rpp"
    path.write_text("<REAPER_PROJECT 0.1 \"6.0\" 0\n  TEMPO inf 4 4\n  <TRACK\n    NAME t\n    <ITEM\n      POSITION 0\n"
                    "      LENGTH inf\n    >\n  >\n>\n")
    project = read_project(path)
    assert project.tempo is None and "Reaper project" in describe_project(project, path.name)


def test_hydrogen_tags_are_placed_in_linear_time(tmp_path):
    from engine.formats.musician_files.daw import read_project

    groups = "".join("<group><patternID>P</patternID></group>" for _ in range(20_000))
    tags = "".join(f"<newTAG><BAR>{n}</BAR><TAG>t{n}</TAG></newTAG>" for n in range(0, 20_000, 2))
    path = tmp_path / "song.h2song"
    path.write_text(f"<song><bpm>120</bpm><patternList><pattern><name>P</name><size>96</size></pattern></patternList>"
                    f"<patternSequence>{groups}</patternSequence><timeline>{tags}</timeline></song>")
    started = time.monotonic()
    project = read_project(path)
    assert time.monotonic() - started < 10
    assert project.markers[1][0] == pytest.approx(2 * 96 / 48 * 0.5)          # bar 2 of half-bar patterns
    assert project.length == pytest.approx(20_000 * 96 / 48 * 0.5)


def test_ardour_position_too_large_for_a_float():
    from engine.formats.musician_files.daw.ardour import _position

    assert _position("a" + "9" * 400, 48000, None) is None and _position("48000", 48000, None) == 1.0


def test_audacity_data_fields_are_kept_bounded():
    from engine.formats.musician_files.daw.audacity import MAX_ELEMENT_TEXT, decode

    names = bytes([15]) + struct.pack("<HH", 1, 7) + b"project"
    doc = bytes([0, 1]) + bytes([1]) + struct.pack("<H", 1) + (bytes([11]) + struct.pack("<i", 100) + b"x" * 100) * 20_000
    started = time.monotonic()
    tree = decode(names, doc)
    assert time.monotonic() - started < 5 and len(tree.children[0].text) == MAX_ELEMENT_TEXT


def test_fingering_search_is_cached():
    from engine.formats.musician_files.chords import find_fingering, parse_chord

    find_fingering.cache_clear()
    chord = parse_chord("F#m7b5")
    first = find_fingering(chord)
    assert find_fingering(chord) is first and find_fingering.cache_info().hits == 1
