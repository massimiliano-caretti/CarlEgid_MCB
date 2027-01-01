"""
engine/domains/arts/film, the computations of the "film" domain agent, on small fixtures whose true values are known by
construction (29.97 drop-frame skips frames 0-1 at each minute but every tenth; a cube LUT round-trips through .3dl; a
recording delayed by 1.25 s syncs at 1.25 s):

  timecode     non drop / drop-frame, rates, arithmetic, rate conversion, invalid drop-frame labels
  screenplay   Fountain elements (title page, headings with numbers, characters with extensions, dual dialogue,
               transitions, notes, boneyard), eighths of a page, stats, FDX write / read, Fountain round trip
  production   breakdown (tags, cast, capitalised candidates), shot list totals, stripboard packing, call sheet TBDs,
               budget totals, take log durations, storyboard / text PDFs
  timeline     build (sequential placement, overlaps refused), EDL / FCPXML / OTIO / MLT round trips, xmeml, render
               command
  analysis     scdet parsing, cut statistics, beat grid on a click track, snapping, multicam sync offsets
  color        .cube / .3dl read / write, trilinear sampling, frame statistics, shot-matching LUT, grade LUT
  processing   filter quoting, stabilise / slow motion / delivery / ducking / reframe commands
  roughcut     lines matched to takes, circled and later takes win ties, merging, missing lines
"""

from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from engine.domains.arts.film import FilmError

SCRIPT = """Title: La Cena
Credit: written by
Author: Max

/* a cut scene
INT. NOWHERE - DAY
*/

INT. CUCINA - NOTTE #1#

ANNA entra con un COLTELLO. [[prop: coltello; costume: cappotto rosso]]

ANNA
(sottovoce)
Sei ancora sveglio?

MARCO (O.S.)
Sì. Vieni qui.

CUT TO:

EXT. GIARDINO - DAY

Marco fuma. Anna lo guarda.

MARCO ^
Bella serata, vero?

ANNA ^
Bellissima.

.FLASHBACK SEQUENCE

> FADE OUT.
"""


# --------------------------------------------------------------------------- #
# Timecode
# --------------------------------------------------------------------------- #

def test_timecode_non_drop_and_drop_frame():
    from engine.domains.arts.film.timecode import frames_to_tc, parse_rate, tc_to_frames

    assert parse_rate("23.976") == Fraction(24000, 1001) and parse_rate("30000/1001") == Fraction(30000, 1001)
    assert parse_rate(29.97) == Fraction(30000, 1001) and parse_rate("25") == 25
    assert frames_to_tc(90000, 25) == "01:00:00:00" and tc_to_frames("01:00:00:00", 25) == 90000
    assert frames_to_tc(1799, "29.97", drop=True) == "00:00:59;29"
    assert frames_to_tc(1800, "29.97", drop=True) == "00:01:00;02"
    assert frames_to_tc(17982, "29.97", drop=True) == "00:10:00;00"
    assert tc_to_frames("00:01:00;02", "29.97") == 1800 and tc_to_frames("01:00:00;00", "29.97") == 107892
    for frames in (0, 1, 1799, 1800, 17981, 17982, 107891, 107892, 250000):
        assert tc_to_frames(frames_to_tc(frames, "59.94", True), "59.94") == frames
    with pytest.raises(FilmError):
        tc_to_frames("00:01:00;00", "29.97")                      # does not exist in drop-frame
    with pytest.raises(FilmError):
        frames_to_tc(10, 25, drop=True)
    with pytest.raises(FilmError):
        tc_to_frames("00:00:00:25", 25)


def test_timecode_actions():
    from engine.domains.arts.film.timecode import compute

    assert compute("add", "25", ["00:00:10:00", "50f", 1.0])["result"]["timecode"] == "00:00:13:00"
    assert compute("subtract", "25", ["00:01:00:00", "00:00:00:01"])["result"]["timecode"] == "00:00:59:24"
    assert compute("duration", "24", ["01:00:00:00", "01:00:30:12"])["result"]["seconds"] == 30.5
    converted = compute("convert_rate", "25", ["01:00:00:00"], to_rate="24")["results"][0]
    assert converted["timecode"] == "01:00:00:00" and converted["frames"] == 86400
    assert compute("convert", "25", ["12.5s"])["results"][0]["frames"] == 312 or \
        compute("convert", "25", ["12.5s"])["results"][0]["frames"] == 313
    with pytest.raises(FilmError):
        compute("nope", "25", ["1"])


# --------------------------------------------------------------------------- #
# Screenplay
# --------------------------------------------------------------------------- #

def test_fountain_elements():
    from engine.domains.arts.film.screenplay import parse_fountain

    script = parse_fountain(SCRIPT)
    assert script.title == "La Cena" and script.title_page["Author"] == "Max"
    kinds = [(e.kind, e.text) for e in script.elements]
    assert ("scene_heading", "INT. NOWHERE - DAY") not in kinds                  # boneyard removed
    assert kinds[0] == ("scene_heading", "INT. CUCINA - NOTTE") and script.elements[0].number == "1"
    assert ("parenthetical", "(sottovoce)") in kinds and ("transition", "CUT TO:") in kinds
    marco = [e for e in script.elements if e.kind == "character" and e.text == "MARCO"]
    assert marco[0].extension == "O.S." and marco[1].dual
    assert ("scene_heading", "FLASHBACK SEQUENCE") in kinds                      # forced heading
    assert kinds[-1] == ("transition", "FADE OUT.")
    assert script.elements[1].notes == ["prop: coltello; costume: cappotto rosso"]
    assert [s.location for s in script.scenes] == ["CUCINA", "GIARDINO", "FLASHBACK SEQUENCE"]
    assert script.scenes[0].int_ext == "INT" and script.scenes[0].time == "NOTTE"
    assert script.scenes[1].int_ext == "EXT" and script.scenes[1].speaking() == ["MARCO", "ANNA"]


def test_page_eighths_and_stats():
    from engine.domains.arts.film.screenplay import LINES_PER_PAGE, eighths_text, parse_fountain, stats

    long_action = "\n\n".join(["INT. ROOM - DAY"] + ["A line of action that is short."] * 54)
    script = parse_fountain(long_action)
    # 1 heading (2 lines) + 54 actions (2 lines each) = 110 lines = 2 pages = 16 eighths
    assert script.scenes[0].lines == 110 and script.scenes[0].eighths == 16 and LINES_PER_PAGE == 55
    assert eighths_text(16) == "2" and eighths_text(3) == "3/8" and eighths_text(13) == "1 5/8"
    result = stats(parse_fountain(SCRIPT))
    assert result["scenes"] == 3 and result["int_ext"]["INT"] == 1 and result["int_ext"]["EXT"] == 1
    words = {c["name"]: c["dialogue_words"] for c in result["characters"]}
    assert words == {"ANNA": 4, "MARCO": 6}
    assert "estimate" in result["method"] or "convention" in result["method"]


def test_fdx_and_fountain_round_trip():
    from engine.domains.arts.film.screenplay import parse_fdx, parse_fountain, write_fdx, write_fountain

    script = parse_fountain(SCRIPT)
    fdx = write_fdx(script)
    assert '<Paragraph Type="Scene Heading" Number="1">' in fdx and "<Text>MARCO (O.S.)</Text>" in fdx
    back = parse_fdx(fdx.encode("utf-8"))
    assert [(e.kind, e.text) for e in back.elements if e.kind != "action"] == \
        [(e.kind, e.text) for e in script.elements if e.kind not in ("action",) and e.kind != "centered"]
    assert back.title == "La Cena"
    again = parse_fountain(write_fountain(script))
    assert [(e.kind, e.text, e.extension, e.dual) for e in again.elements] == \
        [(e.kind, e.text, e.extension, e.dual) for e in script.elements]
    with pytest.raises(FilmError):
        parse_fdx(b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><FinalDraft/>')
    with pytest.raises(FilmError):
        parse_fdx(b"<Other/>")


def test_dialogue_lines_in_order():
    from engine.domains.arts.film.screenplay import dialogue_lines, parse_fountain

    lines = dialogue_lines(parse_fountain(SCRIPT))
    assert [(l["character"], l["text"]) for l in lines] == [
        ("ANNA", "Sei ancora sveglio?"), ("MARCO", "Sì. Vieni qui."), ("MARCO", "Bella serata, vero?"),
        ("ANNA", "Bellissima.")]


# --------------------------------------------------------------------------- #
# Production paperwork
# --------------------------------------------------------------------------- #

def test_breakdown_tags_cast_and_candidates():
    from engine.domains.arts.film.production import breakdown, breakdown_csv
    from engine.domains.arts.film.screenplay import parse_fountain

    result = breakdown(parse_fountain(SCRIPT))
    first, second = result["scenes"][0], result["scenes"][1]
    assert first["cast"] == ["ANNA", "MARCO"] and first["props"] == ["coltello"]
    assert first["costumes"] == ["cappotto rosso"] and first["capitalised_to_check"] == ["COLTELLO"]
    assert second["non_speaking_named"] == [] and second["cast"] == ["MARCO", "ANNA"]
    assert {"item": "coltello", "scenes": ["1"]} in result["by_element"]["props"]
    assert "coltello" in breakdown_csv(result)


def test_shot_list_schedule_budget_take_log():
    from engine.domains.arts.film.production import budget, schedule, shot_list, take_log
    from engine.domains.arts.film.screenplay import parse_fountain

    shots = shot_list([{"scene": "1", "size": "ms", "movement": "dolly", "duration": "0:12"},
                       {"scene": "1", "size": "CU", "duration_s": 4.5},
                       {"scene": "2", "size": "WIDE-ISH", "movement": "wobble", "duration_s": 30}])
    assert shots["per_scene_s"] == {"1": 16.5, "2": 30.0} and shots["total_s"] == 46.5 and shots["total"] == "0:46.5"
    assert len(shots["warnings"]) == 2
    text = "\n\n".join(f"{'INT' if i % 2 else 'EXT'}. PLACE{i % 3} - {'DAY' if i % 4 else 'NIGHT'}\n\n" +
                       "\n\n".join(["Action line."] * 26) for i in range(9))
    script = parse_fountain(text)
    assert all(s.eighths == 8 for s in script.scenes)                       # 2 + 26*2 = 54 lines = 8/8
    plan = schedule(script, 16, "2026-10-09", [0, 1, 2, 3, 4])                 # Friday start
    assert plan["shooting_days"] == 5 and all(d["eighths"] <= 16 for d in plan["days"])
    assert [d["date"] for d in plan["days"]] == ["2026-10-09", "2026-10-12", "2026-10-13", "2026-10-14", "2026-10-15"]
    order = [s["heading"] for d in plan["days"] for s in d["scenes"]]
    assert order.index("EXT. PLACE0 - NIGHT") > order.index("INT. PLACE0 - DAY")      # nights after days
    total = budget([{"category": "crew", "item": "DoP", "quantity": 1, "units": 5, "rate": 400},
                    {"category": "gear", "item": "lights", "quantity": 2, "units": 5, "rate": 60.5}], 10, "EUR")
    assert total["subtotal"] == 2605.0 and total["contingency"] == 260.5 and total["total"] == 2865.5
    log = take_log([{"scene": "1", "shot": "A", "take": 1, "tc_in": "01:00:00:00", "tc_out": "01:00:10:12"},
                    {"scene": "1", "shot": "A", "take": 2, "tc_in": "01:01:00:00", "tc_out": "01:01:05:00",
                     "circled": True}, {"scene": "1", "shot": "B", "take": 1}], "25")
    assert log["takes"][0]["duration_s"] == 10.48 and log["per_shot"]["1/A"]["circled"] == ["2"]
    assert log["uncircled_shots"] == ["1/B"]


def test_call_sheet_never_guesses(tmp_path):
    from engine.domains.arts.film.production import call_sheet, text_pdf

    day = {"day": 2, "date": "2026-10-13", "locations": ["CUCINA"], "cast": ["ANNA"],
           "scenes": [{"scene": "1", "heading": "INT. CUCINA - NOTTE", "length": "2/8", "cast": ["ANNA"]}]}
    markdown, sections = call_sheet({"production": "La Cena", "crew_call": "07:00", "cast_calls": {"ANNA": "07:30"}},
                                    day)
    assert "Crew call: 07:00" in markdown and "ANNA: call 07:30" in markdown
    assert "Nearest hospital: TBD" in markdown and "Weather: TBD" in markdown and "Date: 2026-10-13" in markdown
    target = text_pdf(sections, tmp_path / "sheet.pdf")
    assert target.read_bytes()[:5] == b"%PDF-"


def test_storyboard_pdf(tmp_path):
    from PIL import Image

    from engine.domains.arts.film.production import storyboard_pdf

    image = tmp_path / "f1.png"
    Image.new("RGB", (320, 180), (200, 30, 30)).save(image)
    frames = [{"image": image, "shot": "1A", "size": "WS", "caption": "Anna enters"}] * 7 + [{"caption": "no image"}]
    target = storyboard_pdf(frames, tmp_path / "board.pdf", "La Cena")
    data = target.read_bytes()
    assert data[:5] == b"%PDF-" and data.count(b"/Type /Page\n") + data.count(b"/Type /Page\r") + \
        data.count(b"/Type /Page ") >= 2 or b"/Count 2" in data


# --------------------------------------------------------------------------- #
# Timelines
# --------------------------------------------------------------------------- #

def _timeline():
    from engine.domains.arts.film.timeline import build

    return build([{"source": "/media/a.mov", "in": "00:00:01:00", "out": "00:00:05:00", "name": "A"},
                  {"source": "/media/b.mov", "in": 0, "duration": 2.0},
                  {"source": "/media/music.wav", "in": 0, "out": "150f", "track": "A2", "record_in": "25f"},
                  {"source": "/media/c.mov", "in": "10f", "out": "60f", "track": "V2", "record_in": "00:00:01:00"}],
                 "25", "Cut 1", "01:00:00:00")


def test_build_places_clips_and_refuses_overlaps():
    from engine.domains.arts.film.timeline import build

    timeline = _timeline()
    v1 = timeline.on("V1")
    assert [(c.src_in, c.src_out, c.record_in) for c in v1] == [(25, 125, 0), (0, 50, 100)]
    assert timeline.duration == 175 and timeline.start == 90000
    assert timeline.summary()["duration"] == "00:00:07:00"
    with pytest.raises(FilmError):
        build([{"source": "a", "in": 0, "out": 50}, {"source": "b", "in": 0, "out": 10, "record_in": 10}], 25)
    with pytest.raises(FilmError):
        build([{"source": "a", "in": 50, "out": 10}], 25)


def test_edl_round_trip():
    from engine.domains.arts.film.timeline import read_edl, write_edl

    timeline = _timeline()
    text = write_edl(timeline)
    assert "TITLE: Cut 1" in text and "FCM: NON-DROP FRAME" in text
    assert "001  AX       B     C        00:00:01:00 00:00:05:00 01:00:00:00 01:00:04:00" in text
    assert "* FROM CLIP NAME: A" in text and "* SOURCE FILE: /media/a.mov" in text
    back = read_edl(text, 25)
    assert back.start == 90000 and len(back.clips) == 4
    first = back.on("V1")[0]
    assert (first.source, first.src_in, first.src_out, first.record_in) == ("/media/a.mov", 25, 125, 0)


def test_fcpxml_round_trip():
    from engine.domains.arts.film.timeline import read_fcpxml, write_fcpxml

    text = write_fcpxml(_timeline())
    assert '<fcpxml version="1.10">' in text and 'frameDuration="1/25s"' in text
    assert 'tcStart="3600s"' in text and 'lane="-2"' in text and 'lane="1"' in text
    back = read_fcpxml(text.encode("utf-8"))
    assert back.rate == 25 and back.start == 90000
    got = sorted((c.track, c.source, c.src_in, c.src_out, c.record_in) for c in back.clips)
    want = sorted((c.track, c.source, c.src_in, c.src_out, c.record_in) for c in _timeline().clips)
    assert got == want


def test_otio_round_trip_and_ntsc_rate():
    from engine.domains.arts.film.timeline import build, read_otio, write_otio

    data = json.loads(write_otio(_timeline()))
    assert data["OTIO_SCHEMA"] == "Timeline.1" and data["tracks"]["children"][0]["kind"] == "Video"
    assert data["tracks"]["children"][2]["children"][0]["OTIO_SCHEMA"] == "Gap.1"
    back = read_otio(write_otio(_timeline()))
    assert sorted((c.track, c.src_in, c.src_out, c.record_in) for c in back.clips) == \
        sorted((c.track, c.src_in, c.src_out, c.record_in) for c in _timeline().clips)
    ntsc = build([{"source": "x.mov", "in": 0, "out": "00:00:02:00"}], "23.976")
    assert read_otio(write_otio(ntsc)).rate == Fraction(24000, 1001)


def test_mlt_round_trip_and_xmeml():
    from engine.domains.arts.film.timeline import read_mlt, write_mlt, write_xmeml

    text = write_mlt(_timeline())
    assert 'frame_rate_num="25"' in text and '<entry producer="producer0" in="25" out="124"' in text
    assert '<blank length="25"' in text
    back = read_mlt(text.encode("utf-8"))
    assert sorted((c.track, c.src_in, c.src_out, c.record_in) for c in back.clips) == \
        sorted((c.track, c.src_in, c.src_out, c.record_in) for c in _timeline().clips)
    xmeml = write_xmeml(_timeline())
    assert '<xmeml version="4">' in xmeml and "<timebase>25</timebase>" in xmeml and "<ntsc>FALSE</ntsc>" in xmeml


def test_render_command_shape():
    from engine.domains.arts.film.timeline import render_command

    command = render_command("ffmpeg", _timeline(), Path("/out/x.mp4"), {"/media/a.mov": True, "/media/b.mov": False,
                                                                         "/media/music.wav": True})
    graph = command[command.index("-filter_complex") + 1]
    assert command.count("-i") == 4 and command[-1] == "/out/x.mp4" and "-n" in command
    assert "concat=n=3:v=1:a=1" in graph                     # V1 ends at 6 s, the music at 7 s: black and "adelay=1000|1000" in graph and "amix=inputs=2" in graph
    assert "anullsrc" in graph                                     # b.mov has no sound


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #

def test_scdet_and_cut_statistics():
    from engine.domains.arts.film.analysis import cut_statistics, parse_scdet

    log = ("[scdet @ 0x1] lavfi.scd.score: 45.120, lavfi.scd.time: 2.04\n"
           "[scdet @ 0x1] lavfi.scd.score: 33.000, lavfi.scd.time: 5.5\n")
    assert parse_scdet(log) == [{"time_s": 2.04, "score": 45.12}, {"time_s": 5.5, "score": 33.0}]
    stats = cut_statistics([2.0, 5.0, 6.0, 70.0], 100.0)
    assert stats["shots"] == 5 and stats["cuts"] == 4 and stats["asl_s"] == 20.0 and stats["median_s"] == 3.0
    assert stats["length_classes"]["1-2 s"] == 1 and stats["length_classes"]["over 15 s"] == 2
    assert stats["rhythm_per_minute"] == [{"minute": 1, "cuts": 3}, {"minute": 2, "cuts": 1}]
    assert stats["cuts_per_minute"] == 2.4


def test_beat_grid_on_a_click_track_and_snapping():
    from engine.domains.arts.film.analysis import beat_grid, cuts_every, snap_to_beats

    rate = 22050
    samples = np.zeros(int(rate * 12), dtype=np.float32)
    for beat in np.arange(0.25, 12, 0.5):                                       # 120 BPM, phase 0.25 s
        start = int(beat * rate)
        samples[start:start + 400] = np.sin(np.arange(400) * 0.6) * np.linspace(1, 0, 400)
    grid = beat_grid(samples, rate)
    assert abs(grid["bpm"] - 120) < 2
    assert all(min(abs(g - b) for b in np.arange(0.25, 12, 0.5)) < 0.02 for g in grid["beats"][:20])
    snapped = snap_to_beats([1.3, 4.0], grid["beats"])
    assert abs(snapped[0]["beat_s"] - 1.25) < 0.04 and snapped[0]["snapped"]
    assert cuts_every([0.25, 0.75, 1.25, 1.75], 2) == [0.25, 1.25]
    with pytest.raises(FilmError):
        snap_to_beats([1.0], [])


def test_multicam_sync_offset():
    from engine.domains.arts.film.analysis import sync_offset

    rate = 8000
    rng = np.random.default_rng(3)
    events = np.zeros(rate * 20, dtype=np.float32)
    for start in rng.integers(0, rate * 19, 40):
        events[start:start + 300] += rng.normal(0, 0.5, 300).astype(np.float32)
    reference = events
    other = events[int(1.25 * rate):]                    # the second camera started 1.25 s later
    result = sync_offset(reference, rate, other + rng.normal(0, 0.01, other.size).astype(np.float32), rate)
    assert abs(result["offset_s"] - 1.25) <= 0.002 and result["confidence"] > 0.3
    early = sync_offset(other, rate, reference, rate)
    assert abs(early["offset_s"] + 1.25) <= 0.002


# --------------------------------------------------------------------------- #
# Colour
# --------------------------------------------------------------------------- #

def test_cube_and_3dl_round_trip(tmp_path):
    from engine.domains.arts.film.color import apply_lut, correction_lut, identity, load_lut, read_cube, read_3dl, write_3dl, \
        write_cube

    table = correction_lut(warmth=0.5, size=17)
    cube = read_cube(write_cube(table, 17, "warm"))
    assert cube["size"] == 17 and cube["title"] == "warm" and np.allclose(cube["table"], table, atol=1e-6)
    three = read_3dl(write_3dl(table, 17, 12))
    assert three["bit_depth"] == 12 and np.allclose(three["table"], table, atol=1 / 4095)
    ident = {"size": 9, "domain_min": [0] * 3, "domain_max": [1] * 3, "table": identity(9)}
    assert apply_lut(ident, [0.3, 0.6, 0.1]) == pytest.approx([0.3, 0.6, 0.1], abs=1e-9)
    warm = apply_lut(cube, [0.5, 0.5, 0.5])
    assert warm[0] > 0.5 > warm[2]
    path = tmp_path / "x.cube"
    path.write_text(write_cube(identity(5), 5), encoding="utf-8")
    assert load_lut(path)["size"] == 5
    with pytest.raises(FilmError):
        read_cube("LUT_3D_SIZE 3\n0 0 0\n")
    with pytest.raises(FilmError):
        read_cube("LUT_1D_SIZE 1024\n")


def test_frame_stats_and_matching(tmp_path):
    from PIL import Image

    from engine.domains.arts.film.color import apply_lut, frame_stats, match_lut

    blue = tmp_path / "blue.png"
    grey = tmp_path / "grey.png"
    pixels = np.tile(np.linspace(40, 200, 64, dtype=np.uint8)[:, None], (1, 64))
    Image.fromarray(np.stack([pixels * 0.7, pixels * 0.8, pixels], axis=2).astype(np.uint8)).save(blue)
    Image.fromarray(np.stack([pixels] * 3, axis=2)).save(grey)
    a, b = frame_stats(blue), frame_stats(grey)
    assert "blue" in a["cast"] and b["cast"] == "neutral" and b["clipped_highlights_pct"] == 0.0
    table, how = match_lut(a, b, 17)
    lut = {"size": 17, "domain_min": [0] * 3, "domain_max": [1] * 3, "table": table}
    moved = apply_lut(lut, a["mean_rgb"])
    assert moved == pytest.approx(b["mean_rgb"], abs=0.01) and how["gain_rgb"][0] > 1.0


# --------------------------------------------------------------------------- #
# Processing commands
# --------------------------------------------------------------------------- #

def test_processing_commands():
    from engine.domains.arts.film import processing

    assert processing.quote(Path("/a b/c:d.cube")) == "'/a b/c:d.cube'"
    with pytest.raises(FilmError):
        processing.quote("/it's.cube")
    detect, transform = processing.stabilise_commands("ffmpeg", Path("/in.mp4"), Path("/tmp/t.trf"), Path("/o.mp4"))
    assert "vidstabdetect=shakiness=5:accuracy=15:result='/tmp/t.trf'" in detect and "-y" in detect
    assert any(a.startswith("vidstabtransform=input='/tmp/t.trf'") for a in transform) and "-n" in transform
    slow = processing.slow_motion_command("ffmpeg", Path("/i.mp4"), Path("/o.mp4"), 0.25, 25)
    assert "setpts=PTS/0.250000,minterpolate=fps=25" in slow[slow.index("-vf") + 1] and "-an" in slow
    assert processing.atempo_chain(0.25) == "atempo=0.5,atempo=0.500000"
    with pytest.raises(FilmError):
        processing.slow_motion_command("ffmpeg", Path("/i"), Path("/o"), 2.0, 25)
    vertical = processing.delivery_command("ffmpeg", Path("/i.mp4"), Path("/o.mp4"), "vertical_9x16", (1920, 1080),
                                           50.0, "loudnorm=I=-14", "300")
    vf = vertical[vertical.index("-vf") + 1]
    assert vf.startswith("crop=608:ih:300:0,scale=1080:1920") and "-movflags" in vertical
    assert vertical[vertical.index("-af") + 1] == "loudnorm=I=-14,aresample=48000"
    tv = processing.delivery_command("ffmpeg", Path("/i.mp4"), Path("/o.mov"), "tv_ebu_prores", (1280, 720), 30.0,
                                     has_audio=False)
    assert "fps=25" in tv[tv.index("-vf") + 1] and "-an" in tv and "prores_ks" in tv
    assert processing.PRESETS["tv_ebu_prores"]["lufs"] == -23.0 and processing.PRESETS["tv_atsc_prores"]["lufs"] == -24.0
    duck = processing.ducking_command("ffmpeg", Path("/v.mp4"), Path("/m.wav"), Path("/o.mp4"))
    assert "sidechaincompress" in duck[duck.index("-filter_complex") + 1]
    spans = processing.reframe_positions([(0.5, 0.2), (1.0, 0.25), (3.0, 0.9)], 1920, 608, [2.0], 4.0)
    assert spans == [(0.0, 2.0, 128), (2.0, 4.0, 1312)]
    assert processing.crop_expression(spans) == "if(between(t\\,0.000\\,2.000)\\,128\\,1312)"
    assert processing.dialogue_filters("strong", True) == "highpass=f=80,afftdn=nr=20:nf=-35,deesser"


# --------------------------------------------------------------------------- #
# Rough cut
# --------------------------------------------------------------------------- #

def test_rough_cut_chooses_takes(tmp_path):
    from engine.domains.arts.film.roughcut import Segment, Take, build_cut, load_transcript, match_lines, report

    lines = [{"line": 1, "scene": 1, "character": "ANNA", "text": "Sei ancora sveglio?"},
             {"line": 2, "scene": 1, "character": "MARCO", "text": "Sì, vieni qui."},
             {"line": 3, "scene": 1, "character": "ANNA", "text": "Questa battuta non è mai stata girata."}]
    take1 = Take("/m/t1.mov", [Segment(1.0, 2.0, "sei ancora sveglio", "Anna"),
                               Segment(2.5, 3.5, "si vieni qua", "Marco")], "1-1")
    take2 = Take("/m/t2.mov", [Segment(0.5, 1.6, "Sei ancora sveglio?", "Anna"),
                               Segment(2.0, 3.0, "Sì, vieni qui.", "Marco")], "1-2")
    take3 = Take("/m/t3.mov", [Segment(0.5, 1.6, "Sei ancora sveglio?", "Marco")], "1-3")   # wrong speaker
    matches = match_lines(lines, [take1, take2, take3])
    assert matches[0]["take"] == 1 and matches[1]["take"] == 1 and matches[2]["take"] is None
    timeline = build_cut(matches, [take1, take2, take3], 25)
    assert len(timeline.clips) == 1                                       # same take, continuous: merged
    clip = timeline.clips[0]
    assert (clip.source, clip.src_in, clip.src_out) == ("/m/t2.mov", 6, 85)    # 0.25 s pre-roll, 0.4 s post-roll
    summary = report(matches, [take1, take2, take3], timeline)
    assert summary["matched"] == 2 and summary["missing"][0]["line"] == 3
    circled = Take("/m/t1.mov", take1.segments, "1-1", circled=True)
    same = Take("/m/t4.mov", [Segment(0.0, 1.0, "sei ancora sveglio", "Anna")], "1-4")
    assert match_lines(lines[:1], [circled, same])[0]["take"] == 0          # circled beats later
    assert match_lines(lines[:1], [take1, same])[0]["take"] == 1             # equal: the later take
    srt = tmp_path / "t.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nANNA: Sei ancora sveglio?\n", encoding="utf-8")
    segments, media = load_transcript(srt)
    assert segments[0].speaker == "ANNA" and segments[0].text == "Sei ancora sveglio?" and media == ""
    with pytest.raises(FilmError):
        build_cut(match_lines(lines[2:], [take1]), [take1], 25)
