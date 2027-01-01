"""
Regressions of the arts defects fixed in the review of 2026-10-29: the sync envelope at exactly 1 kHz, Kdenlive's
nested tractors, arc flags kept in an optimised SVG path, prose lines no longer taken for chapters or speakers, zero
values of the film tools kept, and the KDP cover checks (page count required, spine text only above 79 pages).
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from engine.domains.arts.film import processing
from engine.domains.arts.film.analysis import sync_offset
from engine.domains.arts.film.timeline import read_mlt
from engine.domains.arts.film.tools import process as process_tool
from engine.domains.arts.graphics.vectors import optimise_builtin
from engine.domains.arts.writing import printready
from engine.domains.arts.writing.manuscripts import split_chapters
from engine.domains.arts.writing.transcripts import parse_transcript


def _clicks(rate: int, seconds: float, times, rng) -> np.ndarray:
    signal = np.zeros(int(rate * seconds))
    width = int(0.01 * rate)
    for t in times:
        start = int(t * rate)
        signal[start:start + width] = rng.standard_normal(width)
    return signal


@pytest.mark.parametrize("other_rate", [44100, 48000])
def test_sync_offset_is_in_seconds_at_44100_and_across_rates(other_rate):
    rng = np.random.default_rng(0)
    times = np.sort(rng.uniform(1, 80, 60))
    reference = _clicks(44100, 150, times + 60, rng)
    other = _clicks(other_rate, 90, times, rng)
    assert sync_offset(reference, 44100, other, other_rate)["offset_s"] == pytest.approx(60.0, abs=0.002)


KDENLIVE = b"""<?xml version="1.0" encoding="utf-8"?>
<mlt LC_NUMERIC="C" version="7.22.0" title="Kd" producer="main_bin">
 <profile width="1920" height="1080" frame_rate_num="25" frame_rate_den="1"/>
 <producer id="producer0"><property name="resource">/m/a.mp4</property></producer>
 <producer id="producer1"><property name="resource">/m/b.wav</property></producer>
 <producer id="black_track"><property name="resource">black</property></producer>
 <playlist id="main_bin"><entry producer="producer0" in="0" out="10"/></playlist>
 <playlist id="playlist0"><entry producer="producer1" in="0" out="99"/></playlist>
 <playlist id="playlist1"/>
 <tractor id="tractor0"><property name="kdenlive:audio_track">1</property>
  <track hide="video" producer="playlist0"/><track hide="video" producer="playlist1"/></tractor>
 <playlist id="playlist2"><blank length="25"/><entry producer="producer0" in="10" out="59"/></playlist>
 <playlist id="playlist3"/>
 <tractor id="tractor1"><track producer="playlist2"/><track producer="playlist3"/></tractor>
 <tractor id="tractor2" title="Kd"><track producer="black_track"/><track producer="tractor0"/>
  <track producer="tractor1"/></tractor>
</mlt>
"""


def test_kdenlive_nested_tractors_give_every_track():
    clips = read_mlt(KDENLIVE).clips
    assert [(c.track, c.source, c.src_in, c.src_out, c.record_in) for c in clips] == [
        ("A1", "/m/b.wav", 0, 100, 0), ("V1", "/m/a.mp4", 10, 60, 25)]


def test_optimised_svg_keeps_compact_arc_flags():
    svg = '<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0a5 5 0 011 10"/><rect x="1.23456" y="0"/></svg>'
    text, _removed = optimise_builtin(svg, 2)
    assert 'd="M0 0a5 5 0 011 10"' in text and 'x="1.23"' in text


def test_prose_lines_are_not_chapters():
    chapters = split_chapters("Inizio.\nParte di lui voleva restare.\nVivi.\nAltro.")
    assert [c.title for c in chapters] == ["Text"]
    titles = [c.title for c in split_chapters("Capitolo 1\nUno.\nParte prima\nx\nChapter One: Go\ny\nIV.\nz\n"
                                              "Cap. 3\nw\nEpilogo\nFine.")]
    assert titles == ["Capitolo 1", "Parte prima", "Chapter One: Go", "IV.", "Cap. 3", "Epilogo"]


def test_reported_speech_is_not_a_speaker():
    turns = parse_transcript("Anna: Ciao.\nMio padre disse: vieni con me.\nSPEAKER_01: sì.\n"
                             "Dr. Rossi: bene.\nMaria de Filippi: ok")
    assert [t.speaker for t in turns] == ["Anna", "SPEAKER_01", "Dr. Rossi", "Maria de Filippi"]
    assert turns[0].text == "Ciao. Mio padre disse: vieni con me."


def test_zero_values_of_the_film_tools_are_kept(monkeypatch, tmp_path):
    seen = {}

    def ducking(program, source, music, target, music_db, duck_db):
        seen["duck"] = (music_db, duck_db)
        return ["ffmpeg"]

    def chroma(program, source, background, target, colour, similarity, blend, despill, is_image):
        seen["blend"] = blend
        return ["ffmpeg"]

    monkeypatch.setattr(processing, "ducking_command", ducking)
    monkeypatch.setattr(processing, "chroma_key_command", chroma)
    monkeypatch.setattr(process_tool, "_path", lambda arguments, context, key="path": tmp_path / f"{key}.mp4")
    monkeypatch.setattr(process_tool, "_ffmpeg", lambda context: "ffmpeg")
    monkeypatch.setattr(process_tool, "_output", lambda context, stem, suffix: tmp_path / (stem + suffix))
    monkeypatch.setattr(process_tool, "probe", lambda path, context: {"has_video": True})
    monkeypatch.setattr(process_tool, "_prefix", lambda *args: None)
    monkeypatch.setattr(process_tool, "_run", lambda *args: None)
    tool, context = process_tool.FilmProcessTool(), SimpleNamespace()
    tool._duck_music({"music_db": 0, "duck_db": 0}, context)
    tool._chroma_key({"blend": 0}, context)
    assert seen == {"duck": (0.0, 0.0), "blend": 0.0}
    tool._duck_music({}, context)
    tool._chroma_key({}, context)
    assert seen == {"duck": (-6.0, 12.0), "blend": 0.08}


def test_cover_needs_pages_and_spine_text_starts_above_79():
    with pytest.raises(printready.PrintError):
        printready.cover("6x9", 0)
    with pytest.raises(printready.PrintError):
        printready.cover("6x9", 900)
    assert printready.cover("6x9", 79)["spine_text"].startswith("not allowed")
    assert printready.cover("6x9", 80)["spine_text"] == "allowed"
