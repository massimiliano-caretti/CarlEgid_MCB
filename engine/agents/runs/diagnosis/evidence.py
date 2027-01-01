"""
The evidence of a turn beyond its record (read-only, bounded, never raises):

  log_lines()     the engine log lines of the chat (`c=<chat id[:8]>`, engine/core/log_context.py) in the turn's time:
                  warnings, errors and the notable INFO lines (quality lowered, not loaded, fallback, refused...).
                  data/logs/engine.log holds only a clock (HH:MM:SS): the lines are dated walking back from the file's
                  last change, a clock that jumps forward going back being the day before. The tail only
                  (LOG_TAIL_BYTES): an older turn may have none.
  work_files()    the files a tool declares as diagnostic (Tool.diagnostic_files: globs under the chat's working
                  folder, e.g. create_3d_scene's "scene3d/*/plan.json") changed in the turn's time, each as an excerpt:
                  a JSON file as its leaves ("steps[camera].params.shot=wide"), the diagnostic-looking keys first.
                  Only inside that folder (a link that leads out is skipped).
  file_facts()    size and, for a video or an audio file, its length (ffprobe; at most MAX_PROBES files).
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

LOG_TAIL_BYTES = 8 * 2**20
MAX_LOG_LINES = 14
LOG_LINE_CHARS = 260
CLOCK = re.compile(r"^(\d\d):(\d\d):(\d\d) \| (\w+)\s*\| ([\w.]+) \| (.*)$")
# INFO lines worth showing (the engine logs in English): something was lowered, left out, replaced or refused
NOTABLE = re.compile(r"lower|cheaper|not loaded|not found|missing|left out|fall(?:s|ing)? back|fell back|fallback|"
                     r"instead|replaced|refus|skipp|out of time|time ran out|shorter|truncat|timed? ?out|not available|"
                     r"unavailable|not installed|retry|failed|could not|cannot", re.IGNORECASE)
WINDOW_BEFORE_S, WINDOW_AFTER_S = 2, 30
MAX_WORK_FILES = 4
WORK_EXCERPT_CHARS = 1400
MAX_LEAVES = 4000
# Keys a diagnosis looks at first in a work file (any tool's): limits, choices, what went missing
KEY_HINTS = re.compile(r"error|warn|note|missing|skip|fallback|lower|quality|engine|seconds|duration|frames|fps|"
                       r"resolution|samples|camera|distance|position|location|scale|size|subject|asset|path|kit|"
                       r"status|reason|budget|pace|probe", re.IGNORECASE)
MAX_PROBES = 3


def _clock_seconds(match: re.Match) -> int:
    return int(match.group(1)) * 3600 + int(match.group(2)) * 60 + int(match.group(3))


def _midnight(day: date) -> float:
    return time.mktime((day.year, day.month, day.day, 0, 0, 0, 0, 0, -1))


def dated_lines(text: str, last_day: date) -> list[tuple[float, str, str]]:
    """(epoch, level, line) of every log record of the text (a traceback's lines kept with their record)."""
    records: list[list] = []
    for raw in text.splitlines():
        match = CLOCK.match(raw)
        if match:
            records.append([_clock_seconds(match), match.group(4).upper(), raw])
        elif records and raw.strip():
            records[-1][2] += " / " + raw.strip()
    dated, offset, later = [], 0, None
    for seconds, level, line in reversed(records):
        if later is not None and seconds > later + 3600:     # going back, the clock jumped forward: the day before
            offset += 1
        later = seconds
        dated.append((_midnight(last_day - timedelta(days=offset)) + seconds, level, line))
    dated.reverse()
    return dated


def window(started: float | None, ended: float | None, next_started: float | None) -> tuple[float, float] | None:
    """The turn's time for its log lines and work files: a little before it starts, a little after it ends, never
    into the next turn."""
    if started is None:
        return None
    high = (ended or started) + WINDOW_AFTER_S
    return started - WINDOW_BEFORE_S, high if next_started is None else max(started, min(high, next_started))


def log_lines(log_path: Path | None, chat_id: str, span: tuple[float, float] | None) -> list[str]:
    """The chat's warnings, errors and notable lines in the span (each cut to LOG_LINE_CHARS)."""
    if log_path is None or span is None or not chat_id:
        return []
    try:
        size = log_path.stat().st_size
        with log_path.open("rb") as handle:
            handle.seek(max(0, size - LOG_TAIL_BYTES))
            text = handle.read().decode("utf-8", "replace")
        last_day = date.fromtimestamp(log_path.stat().st_mtime)
    except OSError:
        return []
    marker = f"c={chat_id[:8]}"
    low, high = span
    found = []
    for moment, level, line in dated_lines(text, last_day):
        if marker not in line or not low <= moment <= high:
            continue
        if level in ("WARNING", "ERROR", "CRITICAL") or NOTABLE.search(line.split(" | ", 3)[-1]):
            found.append(_compact(line))
    if len(found) > MAX_LOG_LINES:                    # the errors first, then the latest
        errors = [line for line in found if " ERROR " in line or " CRITICAL " in line]
        rest = [line for line in found if line not in errors]
        found = (errors + rest[-max(0, MAX_LOG_LINES - len(errors)):])[:MAX_LOG_LINES]
    return found


def _compact(line: str) -> str:
    """"21:05:12 WARNING engine.tools.media.scene3d: message" (the chat / turn ids dropped)."""
    match = CLOCK.match(line)
    if not match:
        return line[:LOG_LINE_CHARS]
    message = re.sub(r"^\[[^\]]*\]\s*", "", match.group(6))
    text = f"{line[:8]} {match.group(4).upper()} {match.group(5)}: {message}"
    return text if len(text) <= LOG_LINE_CHARS else text[:LOG_LINE_CHARS - 1] + "…"


# ---------------------------------------------------------------- work files

def work_files(workspace: Path | None, names: list[str], tool_lookup: Callable[[str], Any] | None,
               span: tuple[float, float] | None) -> list[dict]:
    """The declared work files of the turn's tools changed in its span: {"tool", "path", "size", "modified", "text"}."""
    if workspace is None or tool_lookup is None or span is None or not workspace.is_dir():
        return []
    try:
        root = workspace.resolve()
    except OSError:
        return []
    low, high = span
    found: list[dict] = []
    for name in dict.fromkeys(names):
        tool = tool_lookup(name)
        for pattern in getattr(tool, "diagnostic_files", ()) or ():
            if Path(pattern).is_absolute() or ".." in Path(pattern).parts:
                continue
            for path in sorted(workspace.glob(pattern), key=_mtime, reverse=True):
                try:
                    resolved, info = path.resolve(), path.stat()
                except OSError:
                    continue
                if not resolved.is_relative_to(root) or not path.is_file() or not low <= info.st_mtime <= high:
                    continue
                found.append({"tool": name, "path": path, "size": info.st_size, "modified": info.st_mtime,
                              "text": excerpt(path)})
                break                                       # the newest file of each pattern
            if len(found) >= MAX_WORK_FILES:
                return found
    return found


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def excerpt(path: Path, limit: int = WORK_EXCERPT_CHARS) -> str:
    """A work file in at most `limit` characters: JSON as its leaves (the diagnostic keys first), else its head."""
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")[:400_000]
    except OSError as exc:
        return f"(not readable: {type(exc).__name__})"
    try:
        data = json.loads(raw)
    except ValueError:
        return raw[:limit]
    leaves = flatten(data)
    first = [leaf for leaf in leaves if KEY_HINTS.search(leaf.split("=", 1)[0])]
    ordered = first + [leaf for leaf in leaves if leaf not in first]
    lines, used = [], 0
    for leaf in ordered:
        if used + len(leaf) + 1 > limit:
            break
        lines.append(leaf)
        used += len(leaf) + 1
    shown = set(lines)
    lines = [leaf for leaf in leaves if leaf in shown]          # back in the file's order
    if len(lines) < len(leaves):
        lines.append(f"(+{len(leaves) - len(lines)} more values)")
    return "\n".join(lines)


def _label(item: Any, index: int) -> str:
    """A list element by its own name when it has one ("kit", "name", "id", "type", "kind"), else its index."""
    if isinstance(item, dict):
        for key in ("kit", "name", "id", "type", "kind"):
            value = item.get(key)
            if isinstance(value, str) and 0 < len(value) <= 40:
                return value
    return str(index)


def flatten(data: Any, prefix: str = "", out: list[str] | None = None) -> list[str]:
    """"path=value" for every leaf (short lists of scalars kept whole), at most MAX_LEAVES."""
    out = [] if out is None else out
    if len(out) >= MAX_LEAVES:
        return out
    if isinstance(data, dict):
        for key, value in data.items():
            flatten(value, f"{prefix}.{key}" if prefix else str(key), out)
    elif isinstance(data, list):
        if all(not isinstance(item, (dict, list)) for item in data) and len(json.dumps(data, default=str)) <= 80:
            out.append(f"{prefix}={json.dumps(data, ensure_ascii=False, default=str)}")
        else:
            for index, item in enumerate(data):
                flatten(item, f"{prefix}[{_label(item, index)}]", out)
    else:
        text = data if isinstance(data, str) else json.dumps(data, default=str)
        out.append(f"{prefix}={text if len(text) <= 120 else text[:119] + '…'}")
    return out


# ---------------------------------------------------------------- made files

def file_facts(files: list[dict], measure: Callable[[Path], float | None] | None = None) -> list[dict]:
    """{"name", "kind", "size", "seconds", "exists"} of each made file (lengths of at most MAX_PROBES media files)."""
    if measure is None:
        from engine.assistant.speech.transcription_quality import media_duration as measure
    facts, probes = [], 0
    for item in files:
        path = Path(str(item.get("path") or ""))
        kind = str(item.get("kind") or "")
        fact = {"name": item.get("name") or path.name, "kind": kind, "size": None, "seconds": None, "exists": False}
        try:
            fact["size"], fact["exists"] = path.stat().st_size, path.is_file()
        except OSError:
            pass
        if fact["exists"] and probes < MAX_PROBES and (kind in ("video", "audio") or path.suffix.lower() in (
                ".mp4", ".mov", ".mkv", ".webm", ".mp3", ".wav", ".ogg", ".flac", ".m4a")):
            probes += 1
            try:
                fact["seconds"] = measure(path)
            except Exception as exc:                  # a missing ffprobe: no length, the rest stays
                logger.debug("Length of %s not measured: %s", path.name, exc)
        facts.append(fact)
    return facts
