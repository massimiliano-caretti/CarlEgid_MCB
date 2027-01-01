"""
The `subtitles` tool: SRT / WebVTT / ASS / SSA files written from a transcription or edited, each one validated
(engine/formats/subtitles). An edited ASS / SSA script stays a script (styles, Comment events and each line's style,
actor, layer and margins kept); convert turns it into SRT / VTT (italic / bold / underline / strike overrides become
tags, the others are dropped) and SRT / VTT into a script with a Default style (engine/formats/subtitles/ass.py).

Actions:
  transcribe   an audio or video file -> timed speech segments (faster-whisper, the same engine as transcribe_audio and
               analyze_video) -> cues split and wrapped to the limits of the `subtitles` settings -> .srt, .vtt,
               .ass or .ssa
  shift        every time (or those from `from` on) moved by shift_ms (negative = earlier)
  retime       times scaled: factor, or from_fps -> to_fps (a frame-rate change), or two sync points [[old, new], ...]
               ("00:01:02,000" or milliseconds) that fix a drift and an offset at once
  split        long cues split, every line re-wrapped and balanced
  merge        short consecutive cues joined; with other_path, two subtitle files combined into one (other_offset_ms
               moves the second one, e.g. by the length of part one)
  renumber     cues sorted by start time and numbered again
  convert      between SRT, VTT, ASS and SSA (format)
  validate     only the report (nothing written)
The original file is never changed: the result goes into the chat's outputs folder with a name that does not
replace an existing file, and the report of validate() follows every written file.

It is NOT one of the core tools: engine/agents/tool_choice/tool_selector/ offers it only when the request mentions subtitles /
captions / .srt / .vtt / .ass / .ssa (several languages), so the prompt of unrelated turns stays byte-identical.
"""

from __future__ import annotations

import asyncio
import math
import re
from pathlib import Path

from engine.coding.workspace.paths import resolve_code_path
from engine.assistant.speech.transcription_quality import QUALITY_PARAMETER
from engine.storage import output_names
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec, brief_properties
from engine.formats.common.budget import check_size
from engine.core.service_views import MediaBackends, SettingsView

SUBTITLE_SUFFIXES = (".srt", ".vtt", ".ass", ".ssa")
OUTPUT_FORMATS = ("srt", "vtt", "ass", "ssa")
ACTIONS = ("transcribe", "shift", "retime", "split", "merge", "renumber", "convert", "validate")
MAX_SUBTITLE_BYTES = 20 * 1024 * 1024
MAX_LISTED_ISSUES = 40


DESCRIPTION = (
    "Writes or edits subtitles (.srt / .vtt / .ass / .ssa) and checks them. action: transcribe (path = audio / "
    "video: local faster-whisper speech recognition), shift, retime (factor, fps change or two sync points), split, merge (short "
    "cues, or a second file), renumber, convert (SRT, VTT, ASS, SSA), validate (report only). Arguments: find_tools "
    "'subtitles <action>'. Results are new validated files in the outputs folder; the original is not changed. "
    "transcribe may first ask fast or accurate. Plain transcript: transcribe_audio; who speaks when: speakers."
)
_TIME = {"type": ["string", "number"], "description": "A time: \"00:01:02,000\" (or 00:01:02.000) or milliseconds"}
_FORMAT = {"type": "string",
           "description": "Output format, srt, vtt, ass or ssa (omitted or other: the input file's format; srt for "
                          "transcribe)"}
PROPERTIES = {
    "action": {"type": "string", "enum": list(ACTIONS), "description": "What to do (see the description)"},
    "path": {"type": "string", "description": "The .srt / .vtt / .ass / .ssa file, or the audio / video file for "
                                              "transcribe (relative paths: the open project / working folder)"},
    "format": _FORMAT,
    "shift_ms": {"type": "integer", "description": "shift: milliseconds (negative = earlier; cues moved before 0 "
                                                   "are dropped)"},
    "from": {**_TIME, "description": "shift: only cues starting at or after this time (\"00:01:02,000\" or ms)"},
    "factor": {"type": "number", "minimum": 0, "description": "retime: time multiplier, 0.01-100 (0 = not given)"},
    "from_fps": {"type": "number", "minimum": 0,
                 "description": "retime: frame rate the subtitles were timed for (with to_fps; 0 = not given)"},
    "to_fps": {"type": "number", "minimum": 0,
               "description": "retime: frame rate of the target video (0 = not given)"},
    "sync": {"type": "array", "maxItems": 2,
             "items": {"type": "array", "minItems": 2, "maxItems": 2, "items": _TIME,
                       "description": "[old time, new time]"},
             "description": "retime: two sync points [[old, new], [old, new]] fixing drift and offset at once"},
    "other_path": {"type": "string", "description": "merge: a second subtitle file appended to the first"},
    "other_offset_ms": {"type": "integer", "default": 0,
                        "description": "merge with other_path: milliseconds added to the second file's times "
                                       "(e.g. the length of part one)"},
    "language": {"type": "string", "description": "transcribe: language code, e.g. 'it' ('auto' or omitted: "
                                                  "speech.stt_language when set, else detected)"},
    "quality": {**QUALITY_PARAMETER, "description": "transcribe: " + QUALITY_PARAMETER["description"]},
    "filename": {"type": "string", "description": "Output file name without extension (omitted: <source "
                                                  "name>_<action>, or the source name for transcribe)"},
}
# The model-facing schema: short descriptions; the catalogue keeps the detailed ones (find_tools 'subtitles
# <action>'), which validation merges back for the action called
INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        **brief_properties({key: spec for key, spec in PROPERTIES.items() if key != "sync"}, {
            "action": "Action", "path": "Subtitle file (transcribe: audio / video; over 1 GB: refused)",
            "format": "srt, vtt, ass or ssa", "shift_ms": "shift: ms (negative = earlier)",
            "from": "shift: from this time",
            "factor": "retime: multiplier", "from_fps": "retime: source fps", "to_fps": "retime: target fps",
            "other_path": "merge: second file", "other_offset_ms": "merge: ms added to other_path",
            "language": "transcribe: code or auto", "quality": "transcribe: only the user's choice",
            "filename": "Output name"}),
        "sync": {"type": "array", "items": {"type": "array"}, "description": "retime: [[old, new], [old, new]]"},
    },
    "required": ["action", "path"],
}
_P = PROPERTIES


def _spec(summary: str, *names: str, required: tuple[str, ...] = ()) -> OperationSpec:
    """One action's arguments (flat catalogue: first-level properties; path is needed by every action)."""
    return OperationSpec(summary, {"type": "object", "properties": {name: _P[name] for name in ("path", *names)},
                                   "required": ["path", *required]})


OPERATIONS = {
    "transcribe": _spec("Subtitles from the speech of an audio / video file (faster-whisper, local; cues split and "
                        "wrapped to the `subtitles` settings; may ask once to download a missing speech model)",
                        "format", "language", "quality", "filename"),
    "shift": _spec("Move every time (or those from `from` on) by shift_ms", "shift_ms", "from", "format", "filename",
                   required=("shift_ms",)),
    "retime": _spec("Scale the times: factor, from_fps -> to_fps, or two sync points", "factor", "from_fps", "to_fps",
                    "sync", "format", "filename"),
    "split": _spec("Split long cues and re-wrap every line to the configured limits", "format", "filename"),
    "merge": _spec("Join short consecutive cues, or append a second file (other_path)", "other_path",
                   "other_offset_ms", "format", "filename"),
    "renumber": _spec("Sort the cues by start time and number them again", "format", "filename"),
    "convert": _spec("Between SRT, VTT, ASS and SSA (style overrides become tags and back)", "format",
                     "filename"),
    "validate": _spec("Only the validation report (nothing written)"),
}


def subtitle_limits(settings):
    from engine.core.settings import SubtitleSettings
    from engine.formats.subtitles import SubtitleLimits

    return SubtitleLimits.from_settings(getattr(settings, "subtitles", None) or SubtitleSettings())


def unique_output(folder: Path, stem: str, suffix: str) -> Path:
    """folder/stem.suffix, or stem_2, stem_3... so that no existing file is replaced."""
    return output_names.unique_output(folder, stem, suffix, fallback="subtitles", safe_suffix=True)


def _time_value(value) -> int:
    from engine.formats.subtitles import parse_time

    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    return parse_time(text)


def _positive(value, name: str) -> float:
    """A positive, finite number argument (a zero frame rate or factor would collapse every time to 0)."""
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a number") from exc
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{name} must be a positive number")
    return number


def read_subtitle_file(path: Path):
    from engine.knowledge.loaders.markup import read_text_guess
    from engine.formats.subtitles import SubtitleError, parse_subtitles

    if path.suffix.lower() not in SUBTITLE_SUFFIXES:
        raise SubtitleError(f"{path.name}: only .srt, .vtt, .ass and .ssa files can be edited")
    check_size(path, MAX_SUBTITLE_BYTES, SubtitleError, "{name} is larger than {mb} MB")
    suffix = path.suffix.lower()
    fmt = "vtt" if suffix == ".vtt" else "ass" if suffix in (".ass", ".ssa") else None    # ass: the dialect is read
    return parse_subtitles(read_text_guess(path), fmt)


def report(cues, limits, problems=None) -> str:
    from engine.formats.subtitles import format_time, validate

    issues = validate(cues, limits, problems)
    errors = sum(1 for issue in issues if issue.level == "error")
    span = f"{format_time(cues[0].start)} - {format_time(cues[-1].end)}" if cues else "no cue"
    head = (f"{len(cues)} cues ({span}). Validation: {errors} errors, {len(issues) - errors} warnings"
            + (" - valid." if not errors else "."))
    listed = [str(issue) for issue in issues[:MAX_LISTED_ISSUES]]
    if len(issues) > MAX_LISTED_ISSUES:
        listed.append(f"... and {len(issues) - MAX_LISTED_ISSUES} more")
    return "\n".join([head, *listed])


class SubtitlesTool(Tool):
    name = "subtitles"
    group = "media"
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path", "other_path")
    description = DESCRIPTION
    input_schema = INPUT_SCHEMA
    operations, operation_key = OPERATIONS, "action"
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return f"subtitles {arguments.get('action', '?')}: {arguments.get('path', '')}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.subtitles import SubtitleError

        action = str(arguments.get("action") or "").strip().lower()
        if action not in ACTIONS:
            return ToolResult.failure(f"action must be one of {', '.join(ACTIONS)}")
        path = resolve_code_path(str(arguments.get("path", "")), context)
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        services: SettingsView = context.services
        limits = subtitle_limits(services.settings)
        try:
            if action == "transcribe":
                return await self._transcribe(path, arguments, context, limits)
            return await asyncio.to_thread(self._edit, action, path, arguments, context, limits)
        except (SubtitleError, ValueError) as exc:
            return ToolResult.failure(str(exc))

    async def _transcribe(self, path: Path, arguments: dict, context: ToolContext, limits) -> ToolResult:
        from engine.formats.subtitles import cues_from_segments, write_subtitles
        from engine.tools.media.generation import MAX_TRANSCRIBE_BYTES

        size = path.stat().st_size
        if size > MAX_TRANSCRIBE_BYTES:
            return ToolResult.failure(f"file too large to transcribe ({size // (1024 * 1024)} MB): extract or cut the "
                                      "audio first (e.g. ffmpeg -i video.mp4 -vn -ac 1 -ar 16000 audio.ogg)")
        from engine.assistant.speech.transcription_quality import decide_async, status_text, transcribe_kwargs

        decision = await decide_async(context, path, arguments.get("quality"))   # said, or asked (review 2026-10-29)
        if decision.question is not None:
            return decision.question
        from engine.assistant.speech.model_download import ensure_speech_model

        refusal = await ensure_speech_model(context, decision.quality)    # the one-time download asks first (D80)
        if refusal:
            return ToolResult.failure(refusal)
        services: MediaBackends = context.services
        stt = services.stt
        await context.status(status_text(path, stt, decision.quality))
        language = arguments.get("language")
        options = transcribe_kwargs(decision.quality)
        segments = await asyncio.to_thread(
            lambda: stt.transcribe_segments(path.read_bytes(), None if language in (None, "", "auto") else language,
                                            **options))
        if not segments:
            return ToolResult.failure("no speech recognised in the file")
        cues = cues_from_segments(segments, limits)
        fmt = str(arguments.get("format") or "srt").lower()
        fmt = fmt if fmt in OUTPUT_FORMATS else "srt"
        target = unique_output(context.workspace / "outputs", str(arguments.get("filename") or path.stem), f".{fmt}")
        target.write_text(write_subtitles(cues, fmt), encoding="utf-8")
        note = f"\n({decision.note})" if decision.note else ""
        return ToolResult(f"Subtitles written from the transcription of {path.name}: {target}\n{report(cues, limits)}{note}",
                          files=[target])

    def _edit(self, action: str, path: Path, arguments: dict, context: ToolContext, limits) -> ToolResult:
        from engine.formats.subtitles import (merge_cues, merge_files, renumber, retime, shift, split_long_cues,
                                      write_subtitles)
        from engine.formats.subtitles.ass import convert_cues
        from engine.formats.subtitles.cues import sync_factor

        source = read_subtitle_file(path)
        if action == "validate":
            return ToolResult(f"{path.name} ({source.format.upper()}): {report(source.cues, limits, source.problems)}")
        cues, note = source.cues, ""
        if action == "shift":
            if arguments.get("shift_ms") in (None, ""):
                raise ValueError("shift needs shift_ms")
            start = _time_value(arguments["from"]) if arguments.get("from") not in (None, "") else None
            cues, dropped = shift(cues, int(arguments["shift_ms"]), start)
            note = f"Shifted by {int(arguments['shift_ms'])} ms" + (f"; {dropped} cues before 0 dropped" if dropped else "")
        elif action == "retime":
            if arguments.get("sync"):
                pairs = arguments["sync"]
                if not isinstance(pairs, list) or not all(isinstance(p, (list, tuple)) and len(p) == 2 for p in pairs):
                    raise ValueError("sync must be [[old, new], [old, new]] time pairs")
                factor, offset = sync_factor([(_time_value(old), _time_value(new)) for old, new in pairs])
            elif arguments.get("from_fps") and arguments.get("to_fps"):
                factor, offset = _positive(arguments["from_fps"], "from_fps") / _positive(arguments["to_fps"], "to_fps"), 0
            elif arguments.get("factor"):
                factor, offset = _positive(arguments["factor"], "factor"), 0
            else:
                raise ValueError("retime needs factor, from_fps + to_fps, or sync")
            cues = retime(cues, factor, offset)
            note = f"Retimed: t' = t x {factor:.6f} {'+' if offset >= 0 else '-'} {abs(offset)} ms"
        elif action == "split":
            cues, count = split_long_cues(cues, limits)
            note = f"{count} long cues split, lines wrapped to {limits.max_chars_per_line} characters"
        elif action == "merge":
            if arguments.get("other_path"):
                other_path = resolve_code_path(str(arguments["other_path"]), context)
                if not other_path.is_file():
                    raise ValueError(f"file not found: {other_path}")
                other = read_subtitle_file(other_path)
                cues = merge_files(cues, convert_cues(other.cues, other.format, source.format),
                                   int(arguments.get("other_offset_ms") or 0))
                note = f"Combined with {other_path.name} ({len(other.cues)} cues)"
            else:
                cues, joined = merge_cues(cues, limits)
                note = f"{joined} short cues joined with their neighbour"
        elif action == "renumber":
            cues = renumber(cues)
            note = "Sorted by start time and renumbered"
        fmt = str(arguments.get("format") or source.format).lower()
        fmt = fmt if fmt in OUTPUT_FORMATS else source.format
        if action == "convert":
            note = f"Converted {source.format.upper()} -> {fmt.upper()}"
            if {source.format, fmt} == {"ass", "ssa"}:
                note += " (the text kept; styles and each line's fields reset to the Default style)"
        cues = convert_cues(cues, source.format, fmt)
        header = source.header if fmt == source.format and fmt != "srt" else None
        stem = str(arguments.get("filename") or f"{path.stem}_{action}")
        same_script = fmt == source.format and path.suffix.lower() in (".ass", ".ssa")
        target = unique_output(context.workspace / "outputs", stem, path.suffix.lower() if same_script else f".{fmt}")
        target.write_text(write_subtitles(cues, fmt, header), encoding="utf-8")
        text = f"{note}. Written: {target} (the original {path.name} is unchanged)\n{report(cues, limits)}"
        services: SettingsView = context.services
        return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars), files=[target])
