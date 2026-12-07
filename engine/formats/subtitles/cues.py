"""
SRT and WebVTT subtitles with exact times (milliseconds): parse, write, validate, edit. ASS / SSA scripts go through
the same parse_subtitles / write_subtitles (formats "ass" and "ssa"), read and written by
engine/formats/subtitles/ass.py; the edits below work on their cues alike.

Parsing (parse_subtitles): the file is split into blocks at blank lines; a block whose line holds "-->" is a cue
(the lines before it: the SRT number or the VTT identifier; after the end time, VTT cue settings such as
"align:start"; the lines after it: the text, tags kept). VTT header blocks before the first cue (STYLE, REGION,
NOTE) are kept and written back; a block that is not understood is reported in `problems`, never silently dropped.
Times are accepted with "," or "." before the milliseconds and with or without hours (00:01.500).

Writing (write_subtitles): SRT is always renumbered 1..n with "HH:MM:SS,mmm"; VTT starts with "WEBVTT", keeps the
header blocks, the identifiers and the cue settings, "HH:MM:SS.mmm". ASS override tags ({\\an8}) are removed when
writing VTT (players show them as text).

Validation (validate): errors = end not after start, negative times, cues out of order, empty text, "-->" in the
text, blocks not understood; warnings = overlapping cues, lines longer than limits.max_chars_per_line, more than
limits.max_lines lines, cues longer than max_cue_s or shorter than min_cue_s, reading speed above max_chars_per_s.

Edits (every one returns new cues, the input is never changed):
  shift            all times (or those from a moment on) moved by +-ms; cues pushed before 0 are cut or dropped
  retime           t' = t * factor + offset: a factor, a frame-rate change (factor = from_fps / to_fps) or two sync
                   points (old -> new at two moments: drift and offset at once)
  split_long_cues  cues longer than max_cue_s or with more text than max_lines x max_chars_per_line are split at
                   word boundaries (time shared in proportion to the characters), lines re-wrapped and balanced
  merge_cues       consecutive short cues (shorter than min_cue_s or with a few characters) close in time are joined
                   when the result still fits the limits
  merge_files      two subtitle files into one (the second shifted by an offset, e.g. the length of part one)
  renumber         cues sorted by start time; numeric identifiers dropped (SRT numbers are written anew)
cues_from_segments(): the timed segments of a transcription (faster-whisper) as cues, split and wrapped to the limits.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace

MAX_INPUT_CHARS = 20 * 1024 * 1024
MAX_CUES = 200_000
TIMING = re.compile(r"^\s*(\S+?)\s*-->\s*(\S+)(.*)$")        # spaces around the arrow are often missing
TIME = re.compile(r"^(?:(\d{1,3}):)?(\d{1,2}):(\d{2})[,.](\d{1,3})$")
ASS_OVERRIDE = re.compile(r"\{\\[^}]*\}")
TAG = re.compile(r"<[^>]+>")
SENTENCE_END = (".", "!", "?", "…", "。", "！", "？")
HEADER_KEYWORDS = ("NOTE", "STYLE", "REGION")


class SubtitleError(ValueError):
    """The file is not a subtitle file that can be read (too large, nothing recognisable)."""


@dataclass(frozen=True)
class SubtitleLimits:
    max_chars_per_line: int = 42
    max_lines: int = 2
    max_cue_s: float = 7.0
    min_cue_s: float = 0.8
    max_chars_per_s: float = 21.0
    merge_gap_ms: int = 500

    @classmethod
    def from_settings(cls, settings) -> "SubtitleLimits":
        names = cls.__dataclass_fields__
        return cls(**{name: getattr(settings, name) for name in names if getattr(settings, name, None) is not None})


@dataclass
class Cue:
    start: int                       # milliseconds
    end: int
    text: str
    identifier: str = ""
    settings: str = ""               # VTT cue settings ("align:start position:10%")

    @property
    def duration_ms(self) -> int:
        return self.end - self.start

    @property
    def plain(self) -> str:
        text = ASS_OVERRIDE.sub("", self.text).replace("\\h", " ").replace("\\n", " ")   # ASS hard space, soft break
        return " ".join(TAG.sub("", text).split())


@dataclass
class SubtitleFile:
    format: str                      # "srt" | "vtt" | "ass" | "ssa"
    cues: list[Cue]
    header: list[str] = field(default_factory=list)       # VTT: text after WEBVTT, then STYLE / REGION / NOTE blocks;
    #                                                       ASS / SSA: every line of the script but the Dialogue events
    problems: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Issue:
    level: str                       # "error" | "warning"
    cue: int                         # 1-based position, 0 = the whole file
    message: str

    def __str__(self) -> str:
        where = f"cue {self.cue}" if self.cue else "file"
        return f"{self.level}: {where}: {self.message}"


# ---------------------------------------------------------------------------
# Times
# ---------------------------------------------------------------------------

def parse_time(text: str) -> int:
    """'01:02:03,456', '01:02:03.456' or '02:03.456' -> milliseconds; ValueError otherwise."""
    match = TIME.match(text.strip())
    if not match:
        raise ValueError(f"not a subtitle time: {text!r}")
    hours, minutes, seconds, fraction = match.groups()
    if int(minutes) > 59 or int(seconds) > 59:
        raise ValueError(f"minutes or seconds above 59: {text!r}")
    return ((int(hours or 0) * 60 + int(minutes)) * 60 + int(seconds)) * 1000 + int(fraction.ljust(3, "0"))


def format_time(ms: int, fmt: str = "srt") -> str:
    ms = max(0, int(round(ms)))
    hours, rest = divmod(ms, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}{',' if fmt == 'srt' else '.'}{millis:03d}"


# ---------------------------------------------------------------------------
# Parse and write
# ---------------------------------------------------------------------------

def detect_format(text: str) -> str:
    from engine.formats.subtitles.ass import looks_like_ass, script_dialect

    if looks_like_ass(text):
        return script_dialect(text)
    return "vtt" if text.lstrip("﻿").lstrip().startswith("WEBVTT") else "srt"


def parse_subtitles(text: str, fmt: str | None = None) -> SubtitleFile:
    if len(text) > MAX_INPUT_CHARS:
        raise SubtitleError(f"subtitle file too large ({len(text):,} characters)")
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    fmt = fmt or detect_format(text)
    if fmt in ("ass", "ssa"):
        from engine.formats.subtitles.ass import parse_ass

        return parse_ass(text)                             # the dialect comes from the script itself
    result = SubtitleFile(fmt, [])
    blocks = re.split(r"\n[ \t]*\n", text)
    if fmt == "vtt" and blocks:
        first = blocks[0].split("\n")
        if first[0].startswith("WEBVTT"):
            if any("-->" in line for line in first[1:]):  # no blank line after WEBVTT: the cue is not header text
                result.header.append(first[0].rstrip())
                blocks = ["\n".join(first[1:])] + blocks[1:]
            else:
                result.header.append("\n".join(first).rstrip())
                blocks = blocks[1:]
    for number, block in enumerate(blocks, 1):
        lines = [line.rstrip() for line in block.split("\n")]
        while lines and not lines[0].strip():
            lines.pop(0)
        if not lines:
            continue
        timing = next((index for index, line in enumerate(lines) if "-->" in line), None)
        if timing is None:
            if fmt == "vtt" and lines[0].split(" ", 1)[0] in HEADER_KEYWORDS:
                if not result.cues:
                    result.header.append("\n".join(lines))
                continue                                  # a NOTE between cues: a comment, not written back
            result.problems.append(f"block {number} has no timing line: {lines[0][:60]!r}")
            continue
        match = TIMING.match(lines[timing])
        try:
            if not match:
                raise ValueError(lines[timing][:80])
            start, end = parse_time(match.group(1)), parse_time(match.group(2))
        except ValueError as exc:
            result.problems.append(f"block {number}: timing not understood ({exc})")
            continue
        identifier = "\n".join(lines[:timing]).strip()
        if fmt == "srt" and identifier.isdigit():
            identifier = ""                               # SRT numbers are positions: written anew
        result.cues.append(Cue(start, end, "\n".join(lines[timing + 1:]).strip("\n"), identifier,
                               match.group(3).strip() if fmt == "vtt" else ""))
        if len(result.cues) > MAX_CUES:
            raise SubtitleError(f"more than {MAX_CUES:,} cues")
    if not result.cues and not result.header:
        raise SubtitleError("no subtitle cue found (neither SRT nor WebVTT)")
    return result


def write_subtitles(cues: list[Cue], fmt: str, header: list[str] | None = None) -> str:
    if fmt in ("ass", "ssa"):
        from engine.formats.subtitles.ass import write_ass

        return write_ass(cues, header, fmt)
    if fmt == "srt":
        return "".join(f"{index}\n{format_time(cue.start)} --> {format_time(cue.end)}\n{cue.text}\n\n"
                       for index, cue in enumerate(cues, 1))
    blocks = list(header or []) or ["WEBVTT"]
    if not blocks[0].startswith("WEBVTT"):
        blocks.insert(0, "WEBVTT")
    for cue in cues:
        timing = f"{format_time(cue.start, 'vtt')} --> {format_time(cue.end, 'vtt')}"
        if cue.settings:
            timing += f" {cue.settings}"
        text = ASS_OVERRIDE.sub("", cue.text)
        identifier = cue.identifier if cue.identifier and "-->" not in cue.identifier else ""
        blocks.append("\n".join(part for part in (identifier, timing, text) if part))
    return "\n\n".join(blocks) + "\n"


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def validate(cues: list[Cue], limits: SubtitleLimits = SubtitleLimits(), problems: list[str] | None = None) -> list[Issue]:
    issues = [Issue("error", 0, problem) for problem in problems or []]
    previous: Cue | None = None
    for index, cue in enumerate(cues, 1):
        if cue.start < 0 or cue.end < 0:
            issues.append(Issue("error", index, "negative time"))
        if cue.end <= cue.start:
            issues.append(Issue("error", index, f"ends ({format_time(cue.end)}) at or before its start ({format_time(cue.start)})"))
        if not cue.plain:
            issues.append(Issue("error", index, "empty text"))
        if "-->" in cue.text:
            issues.append(Issue("error", index, "the text contains '-->' (players read it as a timing line)"))
        if previous is not None:
            if cue.start < previous.start:
                issues.append(Issue("error", index, "starts before the previous cue (out of order: renumber sorts them)"))
            elif cue.start < previous.end:
                issues.append(Issue("warning", index, f"overlaps the previous cue by {previous.end - cue.start} ms"))
        lines = [TAG.sub("", ASS_OVERRIDE.sub("", line)) for line in cue.text.split("\n")]
        longest = max((len(line) for line in lines), default=0)
        if longest > limits.max_chars_per_line:
            issues.append(Issue("warning", index, f"line of {longest} characters (limit {limits.max_chars_per_line})"))
        if len(lines) > limits.max_lines:
            issues.append(Issue("warning", index, f"{len(lines)} lines (limit {limits.max_lines})"))
        seconds = cue.duration_ms / 1000
        if seconds > limits.max_cue_s:
            issues.append(Issue("warning", index, f"lasts {seconds:.1f} s (limit {limits.max_cue_s:g} s)"))
        elif 0 < seconds < limits.min_cue_s:
            issues.append(Issue("warning", index, f"lasts only {seconds:.2f} s (minimum {limits.min_cue_s:g} s)"))
        if seconds > 0 and len(cue.plain) / seconds > limits.max_chars_per_s:
            issues.append(Issue("warning", index, f"{len(cue.plain) / seconds:.0f} characters per second "
                                                  f"(limit {limits.max_chars_per_s:g}): too fast to read"))
        previous = cue
    return issues


# ---------------------------------------------------------------------------
# Edits
# ---------------------------------------------------------------------------

def shift(cues: list[Cue], ms: int, from_ms: int | None = None) -> tuple[list[Cue], int]:
    """(shifted cues, number dropped because they would end before 0)."""
    result, dropped = [], 0
    for cue in cues:
        if from_ms is not None and cue.start < from_ms:
            result.append(replace(cue))
            continue
        start, end = cue.start + ms, cue.end + ms
        if end <= 0:
            dropped += 1
            continue
        result.append(replace(cue, start=max(0, start), end=end))
    return result, dropped


def sync_factor(points: list[tuple[int, int]]) -> tuple[float, int]:
    """(factor, offset) mapping two (old ms, new ms) sync points; ValueError when they cannot."""
    if len(points) != 2:
        raise ValueError("two sync points are needed: [[old, new], [old, new]]")
    (old_a, new_a), (old_b, new_b) = points
    if old_a == old_b:
        raise ValueError("the two sync points must be at different times")
    factor = (new_b - new_a) / (old_b - old_a)
    if factor <= 0:
        raise ValueError("the sync points reverse the time")
    return factor, int(round(new_a - old_a * factor))


def retime(cues: list[Cue], factor: float = 1.0, offset_ms: int = 0) -> list[Cue]:
    if not (0.01 <= factor <= 100):
        raise ValueError(f"factor out of range: {factor}")
    result = []
    for cue in cues:
        start, end = int(round(cue.start * factor + offset_ms)), int(round(cue.end * factor + offset_ms))
        if end > 0:
            result.append(replace(cue, start=max(0, start), end=end))
    return result


def _visible_length(words: list[str]) -> int:
    return len(TAG.sub("", " ".join(words)))


def wrap_text(text: str, max_chars: int, max_lines: int) -> str:
    """The words in at most max_lines lines (balanced for two lines); longer text keeps more lines (validation says so)."""
    words = text.split()
    if not words:
        return ""
    if _visible_length(words) <= max_chars:
        return " ".join(words)
    if max_lines >= 2:
        best = None
        for cut in range(1, len(words)):                 # two lines: the break that minimises the longer line
            widths = (_visible_length(words[:cut]), _visible_length(words[cut:]))
            if max(widths) <= max_chars and (best is None or max(widths) < best[0]):
                best = (max(widths), cut)
        if best is not None:
            return " ".join(words[:best[1]]) + "\n" + " ".join(words[best[1]:])
    lines, current = [], []
    for word in words:                                   # greedy for longer text
        if current and _visible_length(current + [word]) > max_chars:
            lines.append(" ".join(current))
            current = []
        current.append(word)
    lines.append(" ".join(current))
    return "\n".join(lines)


def _chunks(words: list[str], parts: int) -> list[list[str]]:
    """Words in `parts` groups of similar length, a group ending at a sentence end when one is near."""
    total = _visible_length(words)
    target = total / parts
    groups, current = [], []
    for index, word in enumerate(words):
        current.append(word)
        remaining_groups = parts - len(groups) - 1
        left = len(words) - index - 1
        size = _visible_length(current)
        if remaining_groups and left >= remaining_groups and (
                size >= target or (size >= 0.6 * target and word.endswith(SENTENCE_END))):
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    return groups


def split_long_cues(cues: list[Cue], limits: SubtitleLimits = SubtitleLimits()) -> tuple[list[Cue], int]:
    """(cues, number of cues that were split); every cue's lines are re-wrapped to the limits."""
    capacity = limits.max_chars_per_line * limits.max_lines
    result, split = [], 0
    for cue in cues:
        words = cue.text.split()
        length = _visible_length(words)
        parts = max(math.ceil(length / capacity) if capacity else 1,
                    math.ceil(cue.duration_ms / (limits.max_cue_s * 1000)) if limits.max_cue_s > 0 else 1)
        parts = max(1, min(parts, len(words)))
        if parts == 1:
            lines = cue.text.split("\n")
            fits = len(lines) <= limits.max_lines and all(len(TAG.sub("", line)) <= limits.max_chars_per_line
                                                         for line in lines)
            result.append(replace(cue) if fits else
                          replace(cue, text=wrap_text(cue.text, limits.max_chars_per_line, limits.max_lines)))
            continue
        split += 1
        groups = _chunks(words, parts)
        start = cue.start
        for number, group in enumerate(groups):
            end = cue.end if number == len(groups) - 1 else \
                start + int(round(cue.duration_ms * _visible_length(group) / max(1, length)))
            result.append(Cue(start, max(end, start + 1), wrap_text(" ".join(group), limits.max_chars_per_line,
                                                                    limits.max_lines), "", cue.settings))
            start = end
    return result, split


def merge_cues(cues: list[Cue], limits: SubtitleLimits = SubtitleLimits()) -> tuple[list[Cue], int]:
    """(cues, number of joins): consecutive short cues close in time joined while the result fits the limits."""
    short_chars = max(1, limits.max_chars_per_line // 3)
    result: list[Cue] = []
    joined = 0
    for cue in cues:
        if result:
            last = result[-1]
            gap = cue.start - last.end
            text = f"{last.plain} {cue.plain}".strip()
            wrapped = wrap_text(text, limits.max_chars_per_line, limits.max_lines)
            short = (min(last.duration_ms, cue.duration_ms) < limits.min_cue_s * 1000
                     or min(len(last.plain), len(cue.plain)) <= short_chars)
            if (0 <= gap <= limits.merge_gap_ms and short and wrapped.count("\n") < limits.max_lines
                    and (cue.end - last.start) <= limits.max_cue_s * 1000 and last.settings == cue.settings):
                result[-1] = replace(last, end=cue.end, text=wrapped)
                joined += 1
                continue
        result.append(replace(cue))
    return result, joined


def merge_files(first: list[Cue], second: list[Cue], offset_ms: int = 0) -> list[Cue]:
    moved, _ = shift(second, offset_ms) if offset_ms else ([replace(cue) for cue in second], 0)
    return renumber([replace(cue) for cue in first] + moved)


def renumber(cues: list[Cue]) -> list[Cue]:
    ordered = sorted(cues, key=lambda cue: (cue.start, cue.end))
    return [replace(cue, identifier="" if cue.identifier.isdigit() else cue.identifier) for cue in ordered]


def cues_from_segments(segments, limits: SubtitleLimits = SubtitleLimits()) -> list[Cue]:
    """Timed transcription segments [(start_s, end_s, text)] as cues: split, wrapped, never overlapping."""
    cues = [Cue(int(round(float(start) * 1000)), int(round(float(end) * 1000)), " ".join(str(text).split()))
            for start, end, text in segments if str(text).strip()]
    for cue in cues:
        cue.end = max(cue.end, cue.start + 300)
    cues, _ = split_long_cues(renumber(cues), limits)
    for current, following in zip(cues, cues[1:]):
        if current.end > following.start:
            current.end = max(current.start + 1, following.start)
    return cues
