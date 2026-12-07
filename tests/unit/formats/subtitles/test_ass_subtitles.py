"""
F100: ASS / SSA scripts (engine/formats/subtitles/ass.py) through parse_subtitles / write_subtitles and the
`subtitles` tool.

External parse: ffmpeg's own ASS / SSA demuxer and decoder are the reference (ffprobe's packet times, and
ffmpeg -i script.ass out.srt read back by the SRT parser), skipped when ffmpeg is missing (pysubs2 is not installed
in the environments; the tests never install anything). Checked: the cues of a script, of the script written back,
of a shifted script, and of SRT / VTT files converted to a script and back. Also: header, styles, Comment events
and each line's fields kept; SSA v4 (Marked, [V4 Styles]); problems reported; the markup conversions; keyword
selection (".ass" / ".ssa" files yes, the Italian title "dott.ssa" no).
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from engine.formats.subtitles import Cue, parse_subtitles, shift, split_long_cues, write_subtitles
from engine.formats.subtitles.ass import as_markup, convert_cues, from_markup, script_dialect
from tests.unit.formats.subtitles.test_personal_subtitles import run_tool, selected

STYLES = ("Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
          "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
          "MarginR, MarginV, Encoding\n"
          "Style: Default,Arial,20,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,2,2,10,10,10,1\n"
          "Style: Sign,Arial,16,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,2,8,10,10,10,1\n")
ASS = ("[Script Info]\nTitle: Test\nScriptType: v4.00+\nPlayResX: 640\nPlayResY: 360\n\n[V4+ Styles]\n" + STYLES +
       "\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
       "Dialogue: 0,0:00:01.00,0:00:03.50,Default,narrator,0,0,0,,Hello, {\\i1}world{\\i0}!\n"
       "Comment: 0,0:00:02.00,0:00:03.00,Default,,0,0,0,,a note for the translator\n"
       "Dialogue: 0,0:00:04.25,0:00:06.10,Default,host,12,0,0,,First line\\NSecond line\n"
       "Dialogue: 1,0:00:00.50,0:00:02.00,Sign,,0,0,0,,{\\an8\\pos(320,20)}SHOP\n"
       "Dialogue: 0,1:02:03.45,1:02:05.00,Default,,0,0,0,,{\\b1}Bold{\\b0} and\\hspaced\n")
SSA = ("[Script Info]\nScriptType: v4.00\n\n[V4 Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, "
       "SecondaryColour, TertiaryColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, "
       "MarginR, MarginV, AlphaLevel, Encoding\n"
       "Style: Default,Arial,20,16777215,65535,65535,0,0,0,1,2,2,2,10,10,10,0,1\n"
       "\n[Events]\nFormat: Marked, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
       "Dialogue: Marked=0,0:00:02.00,0:00:04.00,Default,,0000,0000,0000,,Old format, still read\n"
       "Dialogue: Marked=0,0:00:05.10,0:00:07.90,Default,,0000,0000,0000,,Two\\Nlines\n")
SRT = ("1\n00:00:01,000 --> 00:00:02,500\nPlain line, with a comma\n\n"
       "2\n00:00:03,120 --> 00:00:05,000\n<i>Tilted</i> and <b>bold</b>\nsecond line\n\n"
       "3\n01:00:00,000 --> 01:00:01,990\n{\\an8}On top\n\n")
VTT = ("WEBVTT\n\nintro\n00:00:00.500 --> 00:00:02.000 align:start\n<v Narrator>Fish &amp; chips</v>\n\n"
       "00:00:02.500 --> 00:00:04.000\n<u>under</u> 3 &gt; 2\n")
FFMPEG, FFPROBE = shutil.which("ffmpeg"), shutil.which("ffprobe")
needs_ffmpeg = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason="ffmpeg (the external ASS reference) not installed")


def reference_cues(path: Path, tmp_path: Path) -> list[tuple[int, int, str]]:
    """ffmpeg's decoding of a subtitle file as (start ms, end ms, plain text), sorted."""
    out = tmp_path / f"{path.stem}_{path.suffix[1:]}_ffmpeg.srt"
    subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", str(path), str(out)], check=True,
                   timeout=60)
    cues = parse_subtitles(out.read_text(encoding="utf-8"), "srt").cues
    return sorted((cue.start, cue.end, cue.plain) for cue in cues)


def packet_times(path: Path) -> list[tuple[int, int]]:
    """ffprobe's demuxer packets (start, end) in ms, sorted."""
    done = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "packet=pts_time,duration_time", "-of", "csv=p=0",
                           str(path)], capture_output=True, text=True, timeout=60, check=True)
    times = []
    for line in done.stdout.split():
        start, duration = (float(value) for value in line.strip(",").split(",")[:2])
        times.append((round(start * 1000), round((start + duration) * 1000)))
    return sorted(times)


def ours(text: str) -> list[tuple[int, int, str]]:
    return sorted((cue.start, cue.end, cue.plain) for cue in parse_subtitles(text).cues)


def test_script_parsed_with_exact_times_fields_and_header():
    parsed = parse_subtitles(ASS)
    assert parsed.format == "ass" and not parsed.problems
    assert [(cue.start, cue.end) for cue in parsed.cues] == [(500, 2000), (1000, 3500), (4250, 6100),
                                                             (3_723_450, 3_725_000)]  # ordered by start
    sign, hello, two_lines, bold = parsed.cues
    assert sign.settings == "1,Sign,,0,0,0," and two_lines.settings == "0,Default,host,12,0,0,"
    assert hello.text == "Hello, {\\i1}world{\\i0}!" and hello.plain == "Hello, world!"
    assert two_lines.text == "First line\nSecond line" and bold.plain == "Bold and spaced"
    assert "Style: Sign,Arial,16" in "\n".join(parsed.header) and "Title: Test" in parsed.header
    assert parsed.header[-1].startswith("Comment: 0,0:00:02.00")          # Comment events kept
    old = parse_subtitles(SSA)
    assert old.format == "ssa" and old.cues[1].text == "Two\nlines" and old.cues[0].settings.startswith("Marked=0,")
    assert script_dialect(SSA) == "ssa" and script_dialect(ASS) == "ass"
    assert script_dialect("[Script Info]\n\n[V4 Styles]\n") == "ssa"


def test_round_trips_keep_styles_fields_and_text():
    for script in (ASS, SSA):
        parsed = parse_subtitles(script)
        again = parse_subtitles(write_subtitles(parsed.cues, parsed.format, parsed.header))
        assert again.format == parsed.format and again.cues == parsed.cues and again.header == parsed.header
    parsed = parse_subtitles(ASS)
    cut, count = split_long_cues([Cue(0, 9000, "word " * 30, "", "0,Sign,host,5,5,5,")])
    assert count and all(cue.settings == "0,Sign,host,5,5,5," for cue in cut)      # a split keeps the line's style
    written = write_subtitles(cut, "ass", parsed.header)
    assert all(line.split(",")[3:5] == ["Sign", "host"] for line in written.splitlines() if line[:9] == "Dialogue:")
    # SRT and VTT through a script and back: centisecond times exact, the four style tags kept
    for source, fmt in ((SRT, "srt"), (VTT, "vtt")):
        first = parse_subtitles(source)
        script = write_subtitles(convert_cues(first.cues, fmt, "ass"), "ass")
        back = convert_cues(parse_subtitles(script).cues, "ass", fmt)
        assert [(c.start, c.end, c.plain) for c in back] == [(c.start, c.end, c.plain) for c in first.cues]
    srt_back = convert_cues(parse_subtitles(write_subtitles(convert_cues(parse_subtitles(SRT).cues, "srt", "ass"),
                                                            "ass")).cues, "ass", "srt")
    assert [c.text for c in srt_back] == ["Plain line, with a comma", "<i>Tilted</i> and <b>bold</b>\nsecond line",
                                         "{\\an8}On top"]
    vtt_script = write_subtitles(convert_cues(parse_subtitles(VTT).cues, "vtt", "ass"), "ass")
    assert "Fish & chips" in vtt_script and "{\\u1}under{\\u0} 3 > 2" in vtt_script and "<v" not in vtt_script
    assert "Fish &amp; chips" in write_subtitles(convert_cues(parse_subtitles(vtt_script).cues, "ass", "vtt"), "vtt")


@needs_ffmpeg
@pytest.mark.parametrize("name, script", [("episode.ass", ASS), ("old.ssa", SSA)])
def test_parse_matches_ffmpeg_and_the_written_script_too(tmp_path, name, script):
    source = tmp_path / name
    source.write_text(script, encoding="utf-8")
    reference = reference_cues(source, tmp_path)
    assert ours(script) == reference
    assert packet_times(source) == [(start, end) for start, end, _text in reference]
    parsed = parse_subtitles(script)
    written = tmp_path / f"written{source.suffix}"
    written.write_text(write_subtitles(parsed.cues, parsed.format, parsed.header), encoding="utf-8")
    assert reference_cues(written, tmp_path) == reference and packet_times(written) == packet_times(source)


@needs_ffmpeg
def test_shifted_script_is_still_read_alike_by_ffmpeg(tmp_path):
    parsed = parse_subtitles(ASS)
    moved, _ = shift(parsed.cues, 1230)                                  # whole centiseconds: exact in ASS
    path = tmp_path / "moved.ass"
    path.write_text(write_subtitles(moved, "ass", parsed.header), encoding="utf-8")
    assert reference_cues(path, tmp_path) == [(start + 1230, end + 1230, text) for start, end, text in ours(ASS)]


@needs_ffmpeg
@pytest.mark.parametrize("source, fmt", [(SRT, "srt"), (VTT, "vtt")])
def test_srt_and_vtt_converted_to_a_script_read_alike_by_ffmpeg(tmp_path, source, fmt):
    original = tmp_path / f"original.{fmt}"
    original.write_text(source, encoding="utf-8")
    for dialect in ("ass", "ssa"):
        script = tmp_path / f"converted.{dialect}"
        cues = convert_cues(parse_subtitles(source).cues, fmt, dialect)
        script.write_text(write_subtitles(cues, dialect), encoding="utf-8")
        assert reference_cues(script, tmp_path) == reference_cues(original, tmp_path)
        assert len(packet_times(script)) == len(cues)


def test_problems_are_reported():
    broken = ASS.replace("Dialogue: 0,0:00:04.25,0:00:06.10,Default,host,12,0,0,,First line",
                         "Dialogue: 0,0:00:04.25,bad,Default,host,12,0,0,,First line")
    broken += "Dialogue: 0,0:00:09.00\nsomething odd\n"
    parsed = parse_subtitles(broken)
    assert len(parsed.cues) == 3 and len(parsed.problems) == 3
    assert any("timing not understood" in p for p in parsed.problems)
    assert any("2 fields, the Format line names 10" in p for p in parsed.problems)
    assert any("not understood: 'something odd'" in p for p in parsed.problems)
    with pytest.raises(ValueError, match="no \\[Events\\] section"):
        parse_subtitles("[Script Info]\nTitle: nothing\n", "ass")


def test_markup_both_ways():
    assert as_markup("{\\an8\\i1}Top{\\i0} line\\hhere\\nand {\\pos(1,2)}there") == \
        "{\\an8}<i>Top</i> line here and there"
    assert as_markup("{\\an8\\b1}a < b & c{\\b0}", "vtt") == "<b>a &lt; b &amp; c</b>"
    assert from_markup("<i>tilted</i> <b>bold</b> <font color=red>red</font>") == \
        "{\\i1}tilted{\\i0} {\\b1}bold{\\b0} red"
    assert from_markup("<c.loud>a &amp; b</c>", "vtt") == "a & b"


def test_tool_edits_a_script_and_converts_it(services, tmp_path):
    script = tmp_path / "episode.ass"
    script.write_text(ASS, encoding="utf-8")
    shifted, _context = run_tool(services, {"action": "shift", "path": str(script), "shift_ms": 2000})
    assert shifted.ok, shifted.output
    out = shifted.files[0]
    assert out.name == "episode_shift.ass"
    text = out.read_text(encoding="utf-8")
    assert "Style: Sign,Arial,16" in text and "Comment: 0,0:00:02.00" in text
    assert "Dialogue: 1,0:00:02.50,0:00:04.00,Sign,,0,0,0,,{\\an8\\pos(320,20)}SHOP" in text
    assert "Dialogue: 0,0:00:06.25,0:00:08.10,Default,host,12,0,0,,First line\\NSecond line" in text
    srt, _ = run_tool(services, {"action": "convert", "path": str(script), "format": "srt"})
    body = srt.files[0].read_text(encoding="utf-8")
    assert srt.files[0].suffix == ".srt" and "Hello, <i>world</i>!" in body and "{\\an8}SHOP" in body
    assert "First line\nSecond line" in body and "\\N" not in body and "pos(" not in body
    vtt, _ = run_tool(services, {"action": "convert", "path": str(script), "format": "vtt"})
    assert vtt.files[0].read_text(encoding="utf-8").startswith("WEBVTT") and "{\\an8}" not in vtt.files[0].read_text()
    ssa = tmp_path / "old.ssa"
    ssa.write_text(SSA, encoding="utf-8")
    renumbered, _ = run_tool(services, {"action": "renumber", "path": str(ssa)})
    assert renumbered.files[0].suffix == ".ssa" and "Marked=0,0:00:05.10" in renumbered.files[0].read_text()
    as_ass, _ = run_tool(services, {"action": "convert", "path": str(ssa), "format": "ass"})
    converted = as_ass.files[0].read_text(encoding="utf-8")
    assert as_ass.files[0].suffix == ".ass" and "styles and each line's fields reset" in as_ass.output
    assert "[V4+ Styles]" in converted and "Dialogue: 0,0:00:02.00,0:00:04.00,Default,,0,0,0,,Old format" in converted
    part = tmp_path / "part2.srt"
    part.write_text("1\n00:00:00,500 --> 00:00:01,500\n<i>Part two</i>\n", encoding="utf-8")
    merged, _ = run_tool(services, {"action": "merge", "path": str(script), "other_path": str(part),
                                    "other_offset_ms": 60000})
    assert "Dialogue: 0,0:01:00.50,0:01:01.50,Default,,0,0,0,,{\\i1}Part two{\\i0}" in \
        merged.files[0].read_text(encoding="utf-8")
    to_script, _ = run_tool(services, {"action": "convert", "path": str(part), "format": "ass"})
    assert to_script.files[0].suffix == ".ass" and parse_subtitles(to_script.files[0].read_text()).cues[0].text == \
        "{\\i1}Part two{\\i0}"
    checked, _ = run_tool(services, {"action": "validate", "path": str(script)})
    assert checked.ok and "episode.ass (ASS): 4 cues" in checked.output


@pytest.mark.parametrize("text, offered", [("shift film.ass by 2 seconds", True), ("correggi episodio.SSA", True),
                                           ("a SubStation Alpha script", True), ("ho visto la dott.ssa ieri", False),
                                           ("la prof.ssa ha detto", False)])
def test_selection_of_script_files(text, offered):
    from engine.tools.framework.registry import ToolRegistry

    assert ("subtitles" in [t.name for t in selected(ToolRegistry(), text)]) is offered
