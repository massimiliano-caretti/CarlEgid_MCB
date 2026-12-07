"""
I44: subtitles written from a transcription or edited (shift, retime, split, merge, renumber, convert), validated.

engine/formats/subtitles/cues.py (parse / write / validate / edits), the `subtitles` tool (engine/tools/media/subtitles.py)
with a mocked speech engine, keyword-only selection (unrelated prompts byte-identical) and a ChatRunner turn.
External parse (F100): ffprobe / ffmpeg read the written SRT and VTT with the same cue count, the same times to the
millisecond and the same text (skipped without ffmpeg); ffmpeg's ASS output read by the ASS parser gives the same cues.
ASS / SSA scripts themselves: test_ass_subtitles.py.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from engine.formats.subtitles import (Cue, SubtitleError, SubtitleLimits, cues_from_segments, format_time, merge_cues,
                              merge_files, parse_subtitles, parse_time, renumber, retime, shift, split_long_cues,
                              validate, write_subtitles)
from engine.formats.subtitles.cues import sync_factor, wrap_text

SRT = """1
00:00:01,000 --> 00:00:03,500
Hello there.

2
00:00:04,000 --> 00:00:06,000
<i>General Kenobi!</i>
"""

VTT = """WEBVTT - film

STYLE
::cue { color: yellow }

intro
00:01.000 --> 00:03.500 align:start
Hello there.

NOTE a comment between cues

00:00:04.000 --> 00:00:06.000
General Kenobi!
"""


# --------------------------------------------------------------------------- #
# Parse / write
# --------------------------------------------------------------------------- #

def test_times_both_separators_and_without_hours():
    assert parse_time("01:02:03,456") == 3723456 and parse_time("02:03.4") == 123400
    assert format_time(3723456) == "01:02:03,456" and format_time(3723456, "vtt") == "01:02:03.456"
    with pytest.raises(ValueError):
        parse_time("00:61:00,000")


def test_srt_round_trip_is_exact():
    parsed = parse_subtitles(SRT)
    assert parsed.format == "srt" and [(c.start, c.end) for c in parsed.cues] == [(1000, 3500), (4000, 6000)]
    assert parsed.cues[1].text == "<i>General Kenobi!</i>" and parsed.cues[1].plain == "General Kenobi!"
    assert write_subtitles(parsed.cues, "srt") == SRT + "\n"


def test_vtt_keeps_header_identifier_settings_and_drops_notes_between_cues():
    parsed = parse_subtitles(VTT)
    assert parsed.format == "vtt" and parsed.header[0] == "WEBVTT - film" and parsed.header[1].startswith("STYLE")
    assert parsed.cues[0].identifier == "intro" and parsed.cues[0].settings == "align:start"
    written = write_subtitles(parsed.cues, "vtt", parsed.header)
    assert written.startswith("WEBVTT - film\n\nSTYLE\n::cue { color: yellow }\n\nintro\n00:00:01.000 --> 00:00:03.500 align:start\n")
    assert "NOTE" not in written and parse_subtitles(written).cues == parsed.cues


def test_conversion_srt_to_vtt_and_back():
    srt = parse_subtitles(SRT)
    vtt = write_subtitles(srt.cues, "vtt")
    assert vtt.startswith("WEBVTT\n\n00:00:01.000 --> 00:00:03.500\nHello there.")
    back = parse_subtitles(vtt)
    assert write_subtitles(back.cues, "srt") == SRT + "\n"
    # ASS override tags never reach a VTT file
    assert "{\\an8}" not in write_subtitles([Cue(0, 1000, "{\\an8}Top")], "vtt")


def test_problems_are_reported_not_silently_dropped():
    parsed = parse_subtitles("1\n00:00:01,000 --> 00:00:02,000\nok\n\n2\n00:00:xx,000 --> 00:00:03,000\nbad\n\njust text\n")
    assert len(parsed.cues) == 1 and len(parsed.problems) == 2
    issues = validate(parsed.cues, problems=parsed.problems)
    assert sum(1 for i in issues if i.level == "error") == 2
    with pytest.raises(SubtitleError):
        parse_subtitles("nothing here")


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #

def test_validation_errors_and_warnings():
    limits = SubtitleLimits(max_chars_per_line=20, max_lines=2, max_cue_s=5, min_cue_s=0.8, max_chars_per_s=15)
    cues = [Cue(1000, 900, "backwards"), Cue(500, 1500, "out of order"), Cue(1400, 2000, "overlap"),
            Cue(3000, 4000, ""), Cue(5000, 12000, "a line that is definitely too long\nsecond\nthird"),
            Cue(13000, 13300, "fast text here"), Cue(14000, 15000, "a --> b")]
    text = "\n".join(str(issue) for issue in validate(cues, limits))
    assert "error: cue 1: ends" in text and "error: cue 2: starts before the previous cue" in text
    assert "warning: cue 3: overlaps the previous cue by 100 ms" in text and "error: cue 4: empty text" in text
    assert "warning: cue 5: line of 34 characters" in text and "warning: cue 5: 3 lines" in text
    assert "warning: cue 5: lasts 7.0 s" in text and "warning: cue 6: lasts only 0.30 s" in text
    assert "characters per second" in text and "error: cue 7: the text contains '-->'" in text
    assert validate(parse_subtitles(SRT).cues) == []


# --------------------------------------------------------------------------- #
# Edits
# --------------------------------------------------------------------------- #

def test_shift_all_or_from_a_moment_and_drop_before_zero():
    cues = parse_subtitles(SRT).cues
    moved, dropped = shift(cues, 1500)
    assert [(c.start, c.end) for c in moved] == [(2500, 5000), (5500, 7500)] and dropped == 0
    later, _ = shift(cues, 1000, from_ms=4000)
    assert [(c.start, c.end) for c in later] == [(1000, 3500), (5000, 7000)]
    earlier, dropped = shift(cues, -4000)
    assert dropped == 1 and [(c.start, c.end) for c in earlier] == [(0, 2000)]
    assert cues[0].start == 1000                          # input unchanged


def test_retime_factor_fps_and_two_sync_points():
    cues = parse_subtitles(SRT).cues
    assert [(c.start, c.end) for c in retime(cues, 2.0)] == [(2000, 7000), (8000, 12000)]
    pal = retime(cues, 23.976 / 25)
    assert pal[1].end == round(6000 * 23.976 / 25)
    factor, offset = sync_factor([(1000, 2000), (4000, 8000)])
    assert factor == 2.0 and offset == 0
    factor, offset = sync_factor([(parse_time("00:00:01,000"), 1500), (parse_time("00:00:04,000"), 4500)])
    assert (factor, offset) == (1.0, 500)
    with pytest.raises(ValueError):
        sync_factor([(1000, 2000), (1000, 3000)])


def test_split_long_cues_at_word_boundaries_with_proportional_time():
    limits = SubtitleLimits(max_chars_per_line=20, max_lines=2, max_cue_s=4)
    long = Cue(0, 10000, "This is a rather long sentence. It keeps going for a while and then it finally ends here.")
    cues, count = split_long_cues([long], limits)
    assert count == 1 and len(cues) >= 3
    assert cues[0].start == 0 and cues[-1].end == 10000
    assert all(a.end == b.start for a, b in zip(cues, cues[1:]))
    assert " ".join(c.plain for c in cues) == long.text
    assert all(len(line) <= 20 for c in cues for line in c.text.split("\n"))
    assert not [i for i in validate(cues, limits) if i.level == "error"]


def test_wrap_balances_two_lines():
    assert wrap_text("one two three four five six", 20, 2) == "one two three\nfour five six"
    assert wrap_text("short", 20, 2) == "short"


def test_merge_short_cues_and_two_files():
    limits = SubtitleLimits(max_chars_per_line=42, merge_gap_ms=300, min_cue_s=0.8)
    cues = [Cue(0, 400, "Yes."), Cue(500, 900, "No!"), Cue(5000, 7000, "A different, longer sentence here.")]
    merged, joined = merge_cues(cues, limits)
    assert joined == 1 and [(c.start, c.end, c.text) for c in merged[:1]] == [(0, 900, "Yes. No!")] and len(merged) == 2
    part2 = [Cue(0, 1000, "second part")]
    combined = merge_files(parse_subtitles(SRT).cues, part2, offset_ms=10000)
    assert [c.start for c in combined] == [1000, 4000, 10000]


def test_renumber_sorts_and_drops_numeric_identifiers():
    cues = [Cue(5000, 6000, "b", "7"), Cue(1000, 2000, "a", "intro")]
    ordered = renumber(cues)
    assert [c.text for c in ordered] == ["a", "b"] and [c.identifier for c in ordered] == ["intro", ""]
    assert write_subtitles(ordered, "srt").startswith("1\n00:00:01,000")


def test_cues_from_transcription_segments():
    segments = [(0.0, 2.0, " Hello everyone."), (1.8, 12.0, "Today we talk about subtitles, how to time them, how to "
                                                            "split them and how to check that they can be read."),
                (12.0, 12.1, "Ok")]
    cues = cues_from_segments(segments, SubtitleLimits())
    assert cues[0].text == "Hello everyone." and cues[0].end <= cues[1].start
    assert all(c.duration_ms <= 7000 for c in cues) and cues[-1].duration_ms >= 300
    assert not [i for i in validate(cues) if i.level == "error"]


# --------------------------------------------------------------------------- #
# The tool
# --------------------------------------------------------------------------- #

def make_context(services, conversation_id="subs"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def run_tool(services, arguments):
    from engine.tools.media.subtitles import SubtitlesTool

    context = make_context(services)
    return asyncio.run(SubtitlesTool().run(arguments, context)), context


def test_tool_edits_write_a_new_file_and_never_overwrite(services, tmp_path):
    source = tmp_path / "film.srt"
    source.write_text(SRT, encoding="utf-8")
    first, context = run_tool(services, {"action": "shift", "path": str(source), "shift_ms": 2000})
    assert first.ok, first.output
    target = context.workspace / "outputs" / "film_shift.srt"
    assert target.is_file() and "00:00:03,000 --> 00:00:05,500" in target.read_text()
    assert "Validation: 0 errors" in first.output and "valid." in first.output
    assert source.read_text() == SRT                      # the original is unchanged
    second, _ = run_tool(services, {"action": "shift", "path": str(source), "shift_ms": 2000})
    assert (context.workspace / "outputs" / "film_shift_2.srt").is_file() and second.files[0].name == "film_shift_2.srt"
    converted, _ = run_tool(services, {"action": "convert", "path": str(source), "format": "vtt"})
    assert converted.files[0].suffix == ".vtt" and converted.files[0].read_text().startswith("WEBVTT")
    retimed, _ = run_tool(services, {"action": "retime", "path": str(source), "sync": [["00:00:01,000", 2000], [4000, 5000]]})
    assert retimed.ok and "00:00:02,000" in retimed.files[0].read_text()
    other = tmp_path / "part2.vtt"
    other.write_text("WEBVTT\n\n00:00.500 --> 00:01.500\nPart two\n", encoding="utf-8")
    merged, _ = run_tool(services, {"action": "merge", "path": str(source), "other_path": str(other), "other_offset_ms": 60000})
    assert "00:01:00,500 --> 00:01:01,500" in merged.files[0].read_text()


def test_tool_validate_and_errors(services, tmp_path):
    bad = tmp_path / "bad.srt"
    bad.write_text("1\n00:00:05,000 --> 00:00:04,000\nback\n", encoding="utf-8")
    result, context = run_tool(services, {"action": "validate", "path": str(bad)})
    assert result.ok and "1 errors" in result.output and not result.files
    assert not list((context.workspace / "outputs").glob("bad*"))
    assert not run_tool(services, {"action": "shift", "path": str(bad)})[0].ok           # shift_ms missing
    assert not run_tool(services, {"action": "nope", "path": str(bad)})[0].ok
    text = tmp_path / "notes.txt"
    text.write_text("x")
    assert "only .srt, .vtt, .ass and .ssa" in run_tool(services, {"action": "split", "path": str(text)})[0].output


def test_tool_transcribe_uses_the_timed_segments(services, tmp_path):
    media = tmp_path / "talk.mp4"
    media.write_bytes(b"\0" * 64)
    calls = []

    def segments(audio, language):
        calls.append(language)
        return [(0.0, 1.5, "Good morning."), (1.6, 4.0, "This is a test of the subtitles.")]

    services.stt = SimpleNamespace(transcribe_segments=segments)
    result, context = run_tool(services, {"action": "transcribe", "path": str(media), "format": "vtt", "language": "en"})
    assert result.ok, result.output
    assert calls == ["en"]
    target = context.workspace / "outputs" / "talk.vtt"
    assert target.read_text().startswith("WEBVTT\n\n00:00:00.000 --> 00:00:01.500\nGood morning.")
    assert "Validation: 0 errors" in result.output
    services.stt = SimpleNamespace(transcribe_segments=lambda audio, language: [])
    assert not run_tool(services, {"action": "transcribe", "path": str(media)})[0].ok


def test_registered_with_a_write_policy_and_limits_from_settings(services):
    from engine.tools.media.subtitles import subtitle_limits

    tool = services.tools.get("subtitles")
    assert tool is not None and services.permissions.policy_for("subtitles") == "auto"
    assert subtitle_limits(services.settings) == SubtitleLimits()
    services.settings.subtitles.max_chars_per_line = 37
    assert subtitle_limits(services.settings).max_chars_per_line == 37


def test_stt_segments_method_returns_timed_text(monkeypatch):
    import numpy as np

    from engine.core.settings import SpeechSettings
    from engine.assistant.speech import speech_to_text

    class Model:
        def transcribe(self, samples, **kwargs):
            return iter([SimpleNamespace(start=0.0, end=1.0, text=" Hi "), SimpleNamespace(start=1, end=2, text=" ")]), None

    stt = speech_to_text.SpeechToText(SpeechSettings())
    monkeypatch.setattr(stt, "_load_model", lambda: Model())
    monkeypatch.setattr(speech_to_text, "decode_audio", lambda data: np.ones(10, dtype=np.float32))
    assert stt.transcribe_segments(b"x") == [(0.0, 1.0, "Hi")]


# --------------------------------------------------------------------------- #
# Tool selection: keyword only, unrelated prompts byte-identical
# --------------------------------------------------------------------------- #

class SameVector:
    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def selected(registry, text, conversation_id=None):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    selector = ToolSelector(registry, SameVector(), "embed-model")
    return asyncio.run(selector.select(text, computer_access=True, conversation_id=conversation_id))


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?", "summarize this pdf report",
                                  "transcribe this recording", "write a caption for the image"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.tools.framework.registry import ToolRegistry, default_tools

    with_tool = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name != "subtitles"]), text, "c1")
    assert "subtitles" not in [t.name for t in with_tool]
    assert json.dumps([t.schema() for t in with_tool]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["sposta i sottotitoli di 2 secondi", "make subtitles for this video", "fix film.srt",
                                  "convert to webvtt", "crea i sottotitoli del video", "sous-titres en avance",
                                  "subtítulos desfasados", "Untertitel verschieben", "субтитры", "字幕", "captions.vtt"])
def test_subtitle_requests_get_the_tool(text):
    from engine.tools.framework.registry import ToolRegistry

    assert "subtitles" in [t.name for t in selected(ToolRegistry(), text)]


# --------------------------------------------------------------------------- #
# Multi-turn through the ChatRunner
# --------------------------------------------------------------------------- #

def test_chat_turns_shift_then_validate(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    source = tmp_path / "movie.srt"
    source.write_text(SRT, encoding="utf-8")
    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("subtitles")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("subtitles", action="shift", path=str(source), shift_ms=-500),
                        {"message": {"content": "Shifted by half a second."}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL, language="en",
                                                               message="The subtitles of movie.srt are late by 0.5 s")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        written = next(a for m in services.conversations.list_messages(conversation["id"]) for a in (m.get("attachments") or [])
                       if a.get("name") == "movie_shift.srt")
        fake.scripts = [call("subtitles", action="validate", path=written["path"]),
                        {"message": {"content": "It is valid."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL, language="en",
                                                                message="Is it valid?")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second

    conversation, first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    tool_messages = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    assert "Shifted by -500 ms" in tool_messages[0]["content"]
    assert "valid." in tool_messages[1]["content"]
    assert any("Shifted by -500 ms" in str(m.get("content")) for m in fake.calls[-2])


def test_timing_without_spaces_and_vtt_cue_right_after_the_header():
    """Code review: "00:00:01,000-->00:00:02,000" was a problem block; a cue glued to WEBVTT became header text."""
    srt = parse_subtitles("1\n00:00:01,000-->00:00:02,500\nTight arrow\n")
    assert [(c.start, c.end, c.text) for c in srt.cues] == [(1000, 2500, "Tight arrow")] and not srt.problems
    vtt = parse_subtitles("WEBVTT\n00:01.000 --> 00:02.000 align:start\nGlued\n\n00:03.000 --> 00:04.000\nNext\n")
    assert vtt.header == ["WEBVTT"]
    assert [(c.start, c.text, c.settings) for c in vtt.cues] == [(1000, "Glued", "align:start"), (3000, "Next", "")]


# --------------------------------------------------------------------------- #
# External parse (F100): ffmpeg / ffprobe read what CarlEgid writes, and CarlEgid reads what ffmpeg writes
# --------------------------------------------------------------------------- #

needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
                                  reason="ffmpeg / ffprobe not installed")


def edited_cues() -> list[Cue]:
    """Cues after the tool's edits: over an hour, multi-line, tags, a VTT setting, a split long cue, a retime."""
    parsed = parse_subtitles(VTT)
    long = Cue(9000, 19000, "This cue is much too long for one screen, so it is split at word boundaries "
               "into several shorter cues that keep their share of the time.")
    cues, _ = split_long_cues(parsed.cues + [long, Cue(3723004, 3724999, "Line one\n<b>line two</b>")])
    cues, _ = shift(retime(cues, 25 / 23.976), -250)
    return cues


def ffprobe_times(path) -> list[tuple[int, int]]:
    done = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "packet=pts,duration", "-of", "csv=p=0",
                           str(path)], capture_output=True, text=True, timeout=60, check=True)
    times = []
    for line in done.stdout.split():
        pts, duration = (int(v) for v in line.strip(",").split(",")[:2])
        times.append((pts, pts + duration))
    return times


def ffmpeg_convert(path, fmt: str) -> str:
    done = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", fmt, "-"], capture_output=True,
                          timeout=60, check=True)
    return done.stdout.decode("utf-8")


@needs_ffmpeg
@pytest.mark.parametrize("fmt", ["srt", "vtt"])
def test_ffmpeg_reads_the_written_files_with_the_same_cues(tmp_path, fmt):
    cues = edited_cues()
    path = tmp_path / f"film.{fmt}"
    path.write_text(write_subtitles(cues, fmt, ["WEBVTT"] if fmt == "vtt" else None), encoding="utf-8")
    assert len(cues) == 5 and any("\n" in c.text for c in cues)
    # Times: every cue, to the millisecond (ffprobe packets: pts and duration in ms)
    assert ffprobe_times(path) == [(c.start, c.end) for c in cues]
    # Text: ffmpeg's own SRT writer, read back by CarlEgid, gives the same cues (the VTT settings are not SRT)
    back = parse_subtitles(ffmpeg_convert(path, "srt"))
    assert not back.problems
    assert [(c.start, c.end, c.text) for c in back.cues] == [(c.start, c.end, c.text) for c in cues]
    # ffmpeg's ASS output, read by CarlEgid's ASS parser: one cue per cue, the same plain text, times within a
    # centisecond (ffmpeg truncates start and duration separately; the scripts themselves: test_ass_subtitles.py)
    dialogues = [line for line in ffmpeg_convert(path, "ass").splitlines() if line.startswith("Dialogue:")]
    assert len(dialogues) == len(cues)
    first = dialogues[0].split(",")
    assert parse_time(first[1] + "0") // 10 == cues[0].start // 10
    script = parse_subtitles(ffmpeg_convert(path, "ass"))
    assert script.format == "ass" and not script.problems and len(script.cues) == len(cues)
    for theirs, mine in zip(sorted(script.cues, key=lambda c: c.start), cues):
        assert theirs.plain == mine.plain
        assert abs(theirs.start - mine.start) < 10 and abs(theirs.end - mine.end) < 20
