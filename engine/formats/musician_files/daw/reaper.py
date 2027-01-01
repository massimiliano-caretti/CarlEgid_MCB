"""
Reaper projects (.rpp): plain text, one setting per line, blocks opened by "<NAME args" and closed by ">".

Read: REAPER_PROJECT's version, TEMPO (bpm, numerator, denominator), SAMPLERATE, MARKER lines (a region is two
MARKER lines with the same number, the first flagged 1), every TRACK block (NAME, VOLPAN volume / pan, MUTESOLO, the
FXCHAIN's plugin blocks VST / VST3 / AU / JS / CLAP / DX / LV2 by their names, ITEM blocks with POSITION, LENGTH,
NAME and their SOURCE: a FILE for audio, the E / e events of an in-project MIDI source counted as notes). Values are
tokenised like Reaper does (double, single or back quotes). Base64 plugin states are skipped.

Write: a project from the JSON description of build.py: tempo, time signature, sample rate, markers, tracks with
volume / pan / mute, audio items (FILE) and MIDI items (notes as E events at 960 ticks per quarter note).
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.formats.musician_files.daw import Clip, DawError, DawTrack, Project, collect_media, finite_number

MAX_LINES = 2_000_000
MAX_DEPTH = 64
PLUGIN_BLOCKS = ("VST", "VST3", "AU", "JS", "CLAP", "DX", "LV2", "AUI")
TOKEN = re.compile(r'"([^"]*)"|\'([^\']*)\'|`([^`]*)`|(\S+)')
PPQ = 960


class Node:
    __slots__ = ("name", "args", "children", "lines")

    def __init__(self, name: str, args: list[str]):
        self.name, self.args = name, args
        self.children: list[Node] = []
        self.lines: list[list[str]] = []

    def first(self, key: str) -> list[str] | None:
        for line in self.lines:
            if line and line[0] == key:
                return line[1:]
        return None

    def all(self, name: str) -> list["Node"]:
        return [c for c in self.children if c.name == name]


def tokens(line: str) -> list[str]:
    return [next(g for g in match.groups() if g is not None) for match in TOKEN.finditer(line)]


def parse_rpp(text: str) -> Node:
    lines = text.splitlines()
    if len(lines) > MAX_LINES:
        raise DawError(f"too many lines ({len(lines):,})")
    root: Node | None = None
    stack: list[Node] = []
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("<"):
            parts = tokens(line[1:])
            node = Node(parts[0].upper() if parts else "", parts[1:])
            if stack:
                stack[-1].children.append(node)
            elif root is None:
                root = node
            else:
                break
            stack.append(node)
            if len(stack) > MAX_DEPTH:
                raise DawError("blocks nested too deeply")
        elif line == ">":
            if stack:
                stack.pop()
        elif stack:
            stack[-1].lines.append(tokens(line))
    if root is None or root.name != "REAPER_PROJECT":
        raise DawError("not a Reaper project (no <REAPER_PROJECT block)")
    return root


def _float(values: list[str] | None, index: int = 0, default: float | None = None) -> float | None:
    value = finite_number(values[index]) if values and len(values) > index else None
    return default if value is None else value


def _source_file(source: Node) -> tuple[str, int]:
    """(file, MIDI note-ons) of an item's SOURCE (a SECTION / reversed source wraps another SOURCE)."""
    for inner in source.all("SOURCE"):
        found = _source_file(inner)
        if found[0] or found[1]:
            return found
    file = source.first("FILE")
    notes = 0
    for line in source.lines:
        if line and line[0] in ("E", "e", "X", "x") and len(line) >= 4:
            try:
                if int(line[2], 16) & 0xF0 == 0x90 and int(line[4] if len(line) > 4 else "0", 16) > 0:
                    notes += 1
            except ValueError:
                continue
    return (file[0] if file else ""), notes


def read_rpp(path: Path) -> Project:
    root = parse_rpp(Path(path).read_text(encoding="utf-8", errors="replace"))
    project = Project("Reaper", Path(path).stem, " ".join(root.args[:2]))
    tempo = root.first("TEMPO")
    if tempo:
        project.tempo = _float(tempo, 0)
        if len(tempo) >= 3 and tempo[1].isdigit() and tempo[2].isdigit():
            project.time_signature = (int(tempo[1]), int(tempo[2]))
    rate = root.first("SAMPLERATE")
    if rate and rate[0].isdigit():
        project.sample_rate = int(rate[0])
    regions: dict[str, tuple[float | None, str]] = {}
    for line in root.lines:
        if line and line[0] == "MARKER" and len(line) >= 3:
            number, position = line[1], _float(line, 2)
            label = line[3] if len(line) > 3 else ""
            flags = int(line[4]) if len(line) > 4 and line[4].lstrip("-").isdigit() else 0
            if flags & 1:
                if number in regions:
                    start, name = regions.pop(number)
                    project.markers.append((start, name, position))
                else:
                    regions[number] = (position, label)
            else:
                project.markers.append((position, label, None))
    project.markers += [(start, name, None) for start, name in regions.values()]
    project.markers.sort(key=lambda m: m[0] or 0)
    end = 0.0
    for node in root.all("TRACK")[:5000]:
        name = (node.first("NAME") or ["Track"])[0] or "Track"
        volpan = node.first("VOLPAN")
        mute = node.first("MUTESOLO")
        track = DawTrack(name, "audio", bool(mute and mute[0] == "1"), _float(volpan, 0), _float(volpan, 1))
        for chain in node.all("FXCHAIN"):
            for plugin in chain.children:
                if plugin.name in PLUGIN_BLOCKS and plugin.args:
                    track.plugins.append(plugin.args[0])
        for item in node.all("ITEM"):
            clip = Clip((item.first("NAME") or [""])[0], _float(item.first("POSITION")), _float(item.first("LENGTH")))
            for source in item.all("SOURCE"):
                clip.media, clip.notes = _source_file(source)
                if source.args and source.args[0].upper() == "MIDI":
                    track.kind = "midi"
            if clip.start is not None and clip.length is not None:
                end = max(end, clip.start + clip.length)
            track.clips.append(clip)
        project.tracks.append(track)
    project.length = end or None
    collect_media(project, Path(path).parent)
    return project


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def _quote(text: str) -> str:
    text = str(text).replace("\n", " ")
    if '"' not in text:
        return f'"{text}"'
    if "'" not in text:
        return f"'{text}'"
    return "`" + text.replace("`", "'") + "`"


def write_rpp(spec: dict) -> str:
    """The project of a validated build.py description."""
    seconds_per_beat = 60.0 / spec["tempo"]
    numerator, denominator = spec["time_signature"]
    out = ['<REAPER_PROJECT 0.1 "6.0/CarlEgid" 0', "  RIPPLE 0", f"  TEMPO {spec['tempo']:g} {numerator} {denominator}",
           f"  SAMPLERATE {spec['sample_rate']} 0 0"]
    for number, marker in enumerate(spec["markers"], 1):
        start = marker["beat"] * seconds_per_beat
        if marker.get("end_beat") is not None:
            out.append(f"  MARKER {number} {start:.6f} {_quote(marker['name'])} 1")
            out.append(f"  MARKER {number} {marker['end_beat'] * seconds_per_beat:.6f} \"\" 1")
        else:
            out.append(f"  MARKER {number} {start:.6f} {_quote(marker['name'])} 0")
    for track in spec["tracks"]:
        out += ["  <TRACK", f"    NAME {_quote(track['name'])}", f"    VOLPAN {track['volume']:g} {track['pan']:g} -1 -1 1",
                f"    MUTESOLO {1 if track['mute'] else 0} 0 0"]
        for clip in track["clips"]:
            out += ["    <ITEM", f"      POSITION {clip['start'] * seconds_per_beat:.6f}",
                    f"      LENGTH {clip['length'] * seconds_per_beat:.6f}", f"      NAME {_quote(clip['name'])}",
                    "      <SOURCE WAVE", f"        FILE {_quote(clip['file'])}", "      >", "    >"]
        if track["notes"]:
            end = max(n["start"] + n["duration"] for n in track["notes"])
            events: list[tuple[int, int, int, int]] = []
            for note in track["notes"]:
                events.append((round(note["start"] * PPQ), 1, note["pitch"], note["velocity"]))
                events.append((round((note["start"] + note["duration"]) * PPQ), 0, note["pitch"], 0))
            events.sort()
            out += ["    <ITEM", "      POSITION 0", f"      LENGTH {end * seconds_per_beat:.6f}",
                    f"      NAME {_quote(track['name'] + ' MIDI')}", "      <SOURCE MIDI", f"        HASDATA 1 {PPQ} QN"]
            previous = 0
            for tick, on, pitch, velocity in events:
                status = 0x90 if on else 0x80
                out.append(f"        E {tick - previous} {status:x} {pitch:02x} {velocity:02x}")
                previous = tick
            out += [f"        E {max(0, round(end * PPQ) - previous)} b0 7b 00", "      >", "    >"]
        out.append("  >")
    out.append(">")
    return "\n".join(out) + "\n"
