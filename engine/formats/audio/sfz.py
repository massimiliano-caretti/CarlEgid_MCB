"""
SFZ instruments (text): <control> / <global> / <master> / <group> / <region> headers with opcode=value pairs.

Read: comments (// and /* */) removed, #define $NAME value substituted, #include "file" followed (only files inside
the instrument's folder, at most MAX_INCLUDE_DEPTH deep and MAX_INCLUDES files), the opcodes of each region inherited
from its <global>, <master> and <group> (control's default_path prefixed to the sample paths, note_offset /
octave_offset applied). A value runs to the next opcode, so sample paths with spaces are kept whole.

The description lists the regions (sample, key range, root key, velocity range, loop mode, round robins / triggers),
the samples referenced and which of them are missing. Nothing is played or executed here (engine/formats/audio/audition.py
plays a few notes with the samples).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.audio import AudioError
from engine.formats.common.budget import check_size

MAX_SFZ_BYTES = 8 * 1024 * 1024
MAX_INCLUDE_DEPTH = 6
MAX_INCLUDES = 200
MAX_REGIONS = 50_000
HEADERS = ("control", "global", "master", "group", "region", "curve", "effect", "midi", "sample")
NOTE_NAMES = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11}
TOKEN = re.compile(r"<(\w+)>|([A-Za-z_][\w$]*)=")


@dataclass
class Region:
    opcodes: dict[str, str]
    sample: str = ""                 # path as written (default_path applied), "/" separators
    low: int = 0
    high: int = 127
    root: int = 60
    low_velocity: int = 1
    high_velocity: int = 127

    def contains(self, key: int, velocity: int = 100) -> bool:
        return self.low <= key <= self.high and self.low_velocity <= velocity <= self.high_velocity


@dataclass
class SfzInstrument:
    path: Path
    regions: list[Region] = field(default_factory=list)
    groups: int = 0
    control: dict[str, str] = field(default_factory=dict)
    includes: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def sample_path(self, region: Region) -> Path:
        return (self.path.parent / region.sample).resolve()


def note_number(text: str, offset: int = 0) -> int:
    """'60', 'c4' (= 60), 'c#4', 'db4', 'a-1' -> MIDI number."""
    value = str(text).strip().lower()
    if re.fullmatch(r"-?\d+", value):
        number = int(value)
    else:
        match = re.fullmatch(r"([a-g])([#b♯♭]?)(-?\d+)", value)
        if not match:
            raise AudioError(f"not a note: {text!r}")
        letter, accidental, octave = match.groups()
        number = 12 * (int(octave) + 1) + NOTE_NAMES[letter] + (1 if accidental in "#♯" and accidental else 0) - \
            (1 if accidental in "b♭" and accidental else 0)
    return max(0, min(127, number + offset))


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


def _expand(path: Path, root: Path, defines: dict[str, str], depth: int, state: dict) -> str:
    if depth > MAX_INCLUDE_DEPTH:
        raise AudioError("#include nested too deep")
    size = path.stat().st_size
    state["bytes"] += size
    if state["bytes"] > MAX_SFZ_BYTES:
        raise AudioError("SFZ text over the limit")
    text = _strip_comments(path.read_bytes().decode("utf-8", "replace"))
    out = []
    for line in text.splitlines():
        stripped = line.strip()
        define = re.match(r"#define\s+(\$\w+)\s+(.*)$", stripped)
        if define:
            defines[define.group(1)] = define.group(2).strip()
            continue
        include = re.match(r'#include\s+"([^"]+)"', stripped)
        if include:
            state["count"] += 1
            if state["count"] > MAX_INCLUDES:
                raise AudioError("too many #include files")
            target = (path.parent / include.group(1).replace("\\", "/")).resolve()
            if not target.is_relative_to(root) or not target.is_file():
                state["notes"].append(f"#include {include.group(1)} not followed (missing or outside the folder)")
                continue
            state["includes"].append(include.group(1))
            out.append(_expand(target, root, defines, depth + 1, state))
            continue
        for name in sorted(defines, key=len, reverse=True):
            line = line.replace(name, defines[name])
        out.append(line)
    return "\n".join(out)


def read_sfz(path: Path) -> SfzInstrument:
    path = Path(path)
    check_size(path, MAX_SFZ_BYTES, AudioError, "SFZ file over the limit")
    state = {"bytes": 0, "count": 0, "notes": [], "includes": []}
    text = _expand(path.resolve(), path.resolve().parent, {}, 0, state)
    instrument = SfzInstrument(path, notes=state["notes"], includes=state["includes"])
    levels: dict[str, dict[str, str]] = {"global": {}, "master": {}, "group": {}}
    current: dict[str, str] | None = None
    header = ""
    matches = list(TOKEN.finditer(text))
    for index, match in enumerate(matches):
        if match.group(1):
            name = match.group(1).lower()
            if header == "region" and current is not None:
                _add_region(instrument, levels, current)
            header = name
            if name in levels:
                levels[name] = {}
                if name == "global":
                    levels["master"], levels["group"] = {}, {}
                elif name == "master":
                    levels["group"] = {}
                else:
                    instrument.groups += 1
                current = levels[name]
            elif name == "region":
                current = {}
            elif name == "control":
                current = instrument.control
            else:
                current = None                       # <curve>, <effect>, <midi>: not used here
                if name not in HEADERS:
                    instrument.notes.append(f"unknown header <{name}>")
            continue
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        value = text[match.end():end].strip()
        if current is not None:
            current[match.group(2).lower()] = value
    if header == "region" and current is not None:
        _add_region(instrument, levels, current)
    if not instrument.regions:
        raise AudioError("no <region> in the SFZ file")
    return instrument


def _add_region(instrument: SfzInstrument, levels: dict, own: dict[str, str]) -> None:
    if len(instrument.regions) >= MAX_REGIONS:
        if not instrument.notes or "regions" not in instrument.notes[-1]:
            instrument.notes.append(f"more than {MAX_REGIONS} regions: the rest is not read")
        return
    opcodes = {**levels["global"], **levels["master"], **levels["group"], **own}
    offset = 0
    try:
        offset = int(instrument.control.get("note_offset", "0") or 0) + \
            12 * int(instrument.control.get("octave_offset", "0") or 0)
    except ValueError:
        pass
    region = Region(opcodes)
    sample = opcodes.get("sample", "")
    if sample and not sample.startswith("*"):                   # *sine, *noise: built-in generators
        sample = instrument.control.get("default_path", "") + sample
    region.sample = sample.replace("\\", "/")
    try:
        if "key" in opcodes:
            region.low = region.high = region.root = note_number(opcodes["key"], offset)
        region.low = note_number(opcodes["lokey"], offset) if "lokey" in opcodes else region.low
        region.high = note_number(opcodes["hikey"], offset) if "hikey" in opcodes else region.high
        if "pitch_keycenter" in opcodes and opcodes["pitch_keycenter"].lower() != "sample":
            region.root = note_number(opcodes["pitch_keycenter"], offset)
        region.low_velocity = int(opcodes.get("lovel", 1))
        region.high_velocity = int(opcodes.get("hivel", 127))
    except (AudioError, ValueError) as exc:
        instrument.notes.append(f"region with {region.sample or 'no sample'}: {exc}")
    instrument.regions.append(region)
