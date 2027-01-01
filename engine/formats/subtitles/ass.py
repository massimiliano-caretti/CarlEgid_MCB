"""
ASS / SSA scripts (Advanced SubStation Alpha v4+, SubStation Alpha v4): the Dialogue events as cues, the rest of the
script kept and written back. parse_subtitles / write_subtitles (cues.py) call this module for the formats "ass" and
"ssa" (the dialect: ScriptType v4.00 or a [V4 Styles] section is SSA, anything else ASS).

Parsing (parse_ass): the [Events] Format line names the fields of every Dialogue line (Layer or Marked, Start, End,
Style, Name, margins, Effect, Text; Text is the last one and may hold commas). Times are H:MM:SS.cc (centiseconds).
In a cue's text the hard line break \\N becomes a new line; override blocks ({\\i1}, {\\an8}, {\\pos(..)}), the soft
break \\n and the hard space \\h stay as written (Cue.plain reads them as spaces). The other fields of the line are
kept in Cue.settings, in Format order, so an edited script keeps each line's style, actor, layer, margins and
effect. Everything else (Script Info, the styles, Comment events, fonts) is the header, written back as it was:
Comment events keep their own times, they are notes, not shown. The cues are ordered by start time (stable: equal
starts keep the script's order, which is the stacking order of players).

Writing (write_ass): the header (or a default one with a Default style for the dialect) and one Dialogue line per
cue, times rounded to the centisecond; a cue without fields gets Layer 0 / Marked=0, the Default style, margins 0.

Conversions (convert_cues), only the texts and fields change:
  ASS / SSA -> SRT / WebVTT  {\\i1} {\\b1} {\\u1} {\\s1} become <i> <b> <u> <s>; an alignment {\\an8} stays for SRT
                            (players read it there; the WebVTT writer drops it); other overrides are dropped; \\h is a
                            no-break space, \\n a space; for WebVTT & and < are escaped;
  SRT / WebVTT -> ASS / SSA  <i> <b> <u> <s> become override blocks, other tags (<font>, <v Name>, <c.x>) are dropped,
                            WebVTT entities decoded; every line gets the Default style;
  ASS <-> SSA                the text stays, the per-line fields are reset (the two Format lines differ) and the
                            target's default header replaces the styles.
"""

from __future__ import annotations

import html
import re
from dataclasses import replace

from engine.formats.subtitles.cues import MAX_CUES, Cue, SubtitleError, SubtitleFile, parse_time

SCRIPT_FORMATS = ("ass", "ssa")
SECTION = re.compile(r"^\s*\[([^\]]+)\]\s*$")
OVERRIDE_BLOCK = re.compile(r"\{([^}]*)\}")
STYLE_TOGGLE = re.compile(r"\\([ibus])([01])(?![0-9])")
ALIGNMENT = re.compile(r"\\an([1-9])")
MARKUP_TAG = re.compile(r"<(/?)([ibus])>", re.IGNORECASE)
ANY_TAG = re.compile(r"<[^>]*>")
TIME_FIELDS = ("start", "end", "text")
STYLE_FORMAT = {
    "ass": "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
           "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
           "MarginR, MarginV, Encoding",
    "ssa": "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, TertiaryColour, BackColour, Bold, "
           "Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, AlphaLevel, Encoding",
}
DEFAULT_STYLE = {
    "ass": "Style: Default,Arial,20,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,2,2,10,10,10,1",
    "ssa": "Style: Default,Arial,20,16777215,65535,65535,0,0,0,1,2,2,2,10,10,10,0,1",
}
EVENT_FORMAT = {
    "ass": ["Layer", "Start", "End", "Style", "Name", "MarginL", "MarginR", "MarginV", "Effect", "Text"],
    "ssa": ["Marked", "Start", "End", "Style", "Name", "MarginL", "MarginR", "MarginV", "Effect", "Text"],
}


def default_header(dialect: str = "ass") -> list[str]:
    dialect = "ssa" if dialect == "ssa" else "ass"
    return ["[Script Info]", f"ScriptType: {'v4.00' if dialect == 'ssa' else 'v4.00+'}", "PlayResX: 384",
            "PlayResY: 288", "", "[V4 Styles]" if dialect == "ssa" else "[V4+ Styles]", STYLE_FORMAT[dialect],
            DEFAULT_STYLE[dialect], "", "[Events]", "Format: " + ", ".join(EVENT_FORMAT[dialect])]


def looks_like_ass(text: str) -> bool:
    head = text.lstrip("﻿").lstrip()[:4096].lower()
    return head.startswith("[script info]") or "\n[events]" in head


def script_dialect(text: str) -> str:
    """'ssa' for a SubStation Alpha v4 script (ScriptType v4.00 without '+', or a [V4 Styles] section), else 'ass'."""
    found = re.search(r"^\s*scripttype\s*:\s*v4\.00(\+?)", text, re.IGNORECASE | re.MULTILINE)
    if found:
        return "ass" if found.group(1) else "ssa"
    return "ssa" if re.search(r"^\s*\[v4 styles\]", text, re.IGNORECASE | re.MULTILINE) else "ass"


def format_ass_time(ms: int) -> str:
    centis = max(0, int(round(ms / 10)))
    hours, rest = divmod(centis, 360_000)
    minutes, rest = divmod(rest, 6000)
    seconds, centis = divmod(rest, 100)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{centis:02d}"


def _fields(line: str) -> list[str]:
    return [name.strip() for name in line.split(":", 1)[1].split(",")]


def parse_ass(text: str) -> SubtitleFile:
    dialect = script_dialect(text)
    result = SubtitleFile(dialect, [])
    header: list[str] = []
    names: list[str] = []
    comments: list[str] = []
    section = ""
    for number, line in enumerate(text.split("\n"), 1):
        found = SECTION.match(line)
        if found:
            section = found.group(1).strip().lower()
            if section != "events":
                header.append(line.rstrip())
            continue
        if section != "events":
            header.append(line.rstrip())
            continue
        kind, _, rest = line.partition(":")
        kind = kind.strip().lower()
        if kind == "format":
            names = _fields(line)
        elif kind == "dialogue":
            cue = _dialogue(rest, names or EVENT_FORMAT[dialect], number, result.problems)
            if cue is not None:
                result.cues.append(cue)
                if len(result.cues) > MAX_CUES:
                    raise SubtitleError(f"more than {MAX_CUES:,} cues")
        elif kind == "comment":
            comments.append(line.rstrip())
        elif line.strip() and not line.lstrip().startswith(";"):
            result.problems.append(f"line {number} of [Events] not understood: {line.strip()[:60]!r}")
    if not names and not result.cues:
        raise SubtitleError("no [Events] section with a Format line (not an ASS / SSA script)")
    while header and not header[-1].strip():
        header.pop()
    result.header = [*header, "", "[Events]", "Format: " + ", ".join(names or EVENT_FORMAT[dialect]), *comments]
    result.cues.sort(key=lambda cue: cue.start)
    return result


def _dialogue(rest: str, names: list[str], number: int, problems: list[str]) -> Cue | None:
    values = rest.lstrip().split(",", len(names) - 1)
    if len(values) != len(names):
        problems.append(f"line {number}: {len(values)} fields, the Format line names {len(names)}")
        return None
    row = dict(zip((name.lower() for name in names), values))
    try:
        start, end = parse_time(row.get("start", "").strip()), parse_time(row.get("end", "").strip())
    except ValueError as exc:
        problems.append(f"line {number}: timing not understood ({exc})")
        return None
    others = [value.strip() for name, value in zip(names, values) if name.lower() not in TIME_FIELDS]
    return Cue(start, end, row.get("text", "").rstrip("\r").replace("\\N", "\n"), "", ",".join(others))


def write_ass(cues: list[Cue], header: list[str] | None = None, dialect: str = "ass") -> str:
    """The script: the header kept (or the dialect's default one) and one Dialogue line per cue."""
    lines = list(header or default_header(dialect))
    format_line = next((line for line in reversed(lines) if line.lower().startswith("format:")), None)
    names = _fields(format_line) if format_line else EVENT_FORMAT["ssa" if dialect == "ssa" else "ass"]
    others = [name for name in names if name.lower() not in TIME_FIELDS]
    for cue in cues:
        kept = cue.settings.split(",") if cue.settings else []
        fields = dict(zip(others, kept)) if len(kept) == len(others) else {}
        values = []
        for name in names:
            key = name.lower()
            if key == "start":
                values.append(format_ass_time(cue.start))
            elif key == "end":
                values.append(format_ass_time(cue.end))
            elif key == "text":
                values.append(cue.text.replace("\r", "").replace("\n", "\\N"))
            else:
                values.append(fields.get(name, _default_field(key)))
        lines.append("Dialogue: " + ",".join(values))
    return "\n".join(lines) + "\n"


def _default_field(name: str) -> str:
    return {"layer": "0", "marked": "Marked=0", "style": "Default", "marginl": "0", "marginr": "0",
            "marginv": "0"}.get(name, "")


# --------------------------------------------------------------------------- #
# Markup between ASS / SSA and SRT / WebVTT
# --------------------------------------------------------------------------- #

def as_markup(text: str, target: str = "srt") -> str:
    """ASS cue text as SRT / WebVTT text (see the module text)."""
    def block(match: re.Match) -> str:
        overrides = match.group(1)
        position = ALIGNMENT.search(overrides)
        return ("{\\an" + position.group(1) + "}" if position and target == "srt" else "") + \
            "".join(f"<{'/' if state == '0' else ''}{tag}>" for tag, state in STYLE_TOGGLE.findall(overrides))

    if target == "vtt":
        text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return OVERRIDE_BLOCK.sub(block, text).replace("\\h", " ").replace("\\n", " ")


def from_markup(text: str, source: str = "srt") -> str:
    """SRT / WebVTT cue text as ASS text (see the module text)."""
    converted = MARKUP_TAG.sub(lambda m: "{\\" + m.group(2).lower() + ("0" if m.group(1) else "1") + "}", text)
    converted = ANY_TAG.sub("", converted)
    return html.unescape(converted) if source == "vtt" else converted


def convert_cues(cues: list[Cue], source: str, target: str) -> list[Cue]:
    """Cues of a `source` file ready to be written as `target` (see the module text)."""
    if source == target or (source not in SCRIPT_FORMATS and target not in SCRIPT_FORMATS):
        return cues
    if source in SCRIPT_FORMATS and target in SCRIPT_FORMATS:
        return [replace(cue, settings="") for cue in cues]
    if source in SCRIPT_FORMATS:
        return [replace(cue, text=as_markup(cue.text, target), settings="", identifier="") for cue in cues]
    return [replace(cue, text=from_markup(cue.text, source), settings="", identifier="") for cue in cues]
