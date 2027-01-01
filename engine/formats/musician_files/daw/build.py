"""
The JSON description create_daw_project accepts, written as a Reaper (.rpp), LMMS (.mmp) or Hydrogen (.h2song)
project, then read back by CarlEgid's reader and compared with the description.

Description (times in quarter-note beats):
  {"title", "tempo": 120, "time_signature": "4/4", "sample_rate": 44100,
   "markers": [{"name": "Verse", "beat": 16, "end_beat": 48 (a region; Reaper)}],
   "tracks": [{"name", "volume": 1.0 (linear; or "volume_db": -6), "pan": 0 (-1..1), "mute": false,
               "clips": [{"file": "audio/guitar.wav", "start": 0, "length": 16, "name"}],
               "notes": [{"pitch": "C4" or 60, "start": 0, "duration": 1, "velocity": 100}]}],
   Hydrogen: "instruments": [{"name": "Kick", "sample": "kick.wav", "volume": 1, "drum": "kick"}],
             "patterns": [{"name": "Beat", "length": 4, "hits": [{"instrument": "Kick" or 0, "beat": 0, "velocity": 0.8}]}],
             "sequence": ["Beat", "Beat"]}
Reaper and LMMS take the tracks (audio clips and MIDI notes); Hydrogen takes instruments, patterns and the sequence
(markers become timeline tags at their bar). An LMMS track with both notes and clips becomes two tracks
(instrument + sample). Audio files are referenced, never copied or checked for content.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

from engine.formats.musician_files.daw import DawError

WRITABLE = {"reaper": ".rpp", "lmms": ".mmp", "hydrogen": ".h2song"}
MAX_TRACKS = 256
MAX_NOTES = 100_000
MAX_ITEMS = 10_000


def _number(value, what: str, low: float, high: float, default: float | None = None) -> float:
    if value is None or value == "":
        if default is None:
            raise DawError(f"{what} is missing")
        return default
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise DawError(f"{what} must be a number (got {value!r})") from exc
    if not math.isfinite(number) or not low <= number <= high:
        raise DawError(f"{what} must be between {low:g} and {high:g} (got {number:g})")
    return number


def _text(value, default: str = "", limit: int = 200) -> str:
    return re.sub(r"[\x00-\x1f]", " ", str(value if value is not None else default))[:limit].strip() or default


def normalize(raw: dict, fmt: str) -> dict:
    from engine.formats.midi.theory import parse_drum, parse_note

    if not isinstance(raw, dict):
        raise DawError("the project must be a JSON object (title, tempo, tracks...)")
    if fmt not in WRITABLE:
        raise DawError(f"format {fmt!r} cannot be written (use {', '.join(WRITABLE)}; Ardour, Audacity and Ableton are read only)")
    time_text = str(raw.get("time_signature") or "4/4")
    match = re.match(r"^\s*(\d+)\s*/\s*(\d+)\s*$", time_text)
    if not match or not 1 <= int(match.group(1)) <= 32 or int(match.group(2)) not in (1, 2, 4, 8, 16, 32):
        raise DawError(f"time_signature {time_text!r} not understood (use e.g. 4/4, 3/4, 6/8)")
    spec = {"title": _text(raw.get("title")), "tempo": _number(raw.get("tempo"), "tempo", 20, 999, 120.0),
            "time_signature": (int(match.group(1)), int(match.group(2))),
            "sample_rate": int(_number(raw.get("sample_rate"), "sample_rate", 8000, 384000, 44100)),
            "markers": [], "tracks": [], "instruments": [], "patterns": [], "sequence": [], "tags": []}
    beat_seconds = 60.0 / spec["tempo"]
    for number, marker in enumerate((raw.get("markers") or [])[:MAX_ITEMS], 1):
        if not isinstance(marker, dict):
            raise DawError(f"marker {number} must be an object with name and beat")
        beat = marker.get("beat")
        if beat is None and marker.get("time") is not None:
            beat = _number(marker["time"], f"marker {number} time", 0, 1e6) / beat_seconds
        end = marker.get("end_beat")
        spec["markers"].append({"name": _text(marker.get("name"), f"Marker {number}"),
                                "beat": _number(beat, f"marker {number} beat", 0, 1e6, 0.0),
                                "end_beat": _number(end, f"marker {number} end_beat", 0, 1e6) if end is not None else None})
    notes_total = 0
    tracks = raw.get("tracks") or []
    if not isinstance(tracks, list) or len(tracks) > MAX_TRACKS:
        raise DawError(f"tracks must be a list of at most {MAX_TRACKS} objects")
    for number, track in enumerate(tracks, 1):
        if not isinstance(track, dict):
            raise DawError(f"track {number} must be an object")
        volume = track.get("volume")
        if volume is None and track.get("volume_db") is not None:
            volume = 10 ** (_number(track["volume_db"], f"track {number} volume_db", -150, 24) / 20)
        item = {"name": _text(track.get("name"), f"Track {number}", 80),
                "volume": _number(volume, f"track {number} volume", 0, 4, 1.0),
                "pan": _number(track.get("pan"), f"track {number} pan", -1, 1, 0.0), "mute": bool(track.get("mute")),
                "clips": [], "notes": []}
        for index, clip in enumerate((track.get("clips") or [])[:MAX_ITEMS], 1):
            if not isinstance(clip, dict) or not str(clip.get("file") or "").strip():
                raise DawError(f"track {number} clip {index} needs a file")
            item["clips"].append({"file": _text(clip["file"], limit=1000), "name": _text(clip.get("name"), Path(str(clip["file"])).stem),
                                  "start": _number(clip.get("start"), f"track {number} clip {index} start", 0, 1e6, 0.0),
                                  "length": _number(clip.get("length"), f"track {number} clip {index} length", 1e-3, 1e6, 4.0)})
        for index, note in enumerate(track.get("notes") or [], 1):
            notes_total += 1
            if notes_total > MAX_NOTES:
                raise DawError(f"too many notes (limit {MAX_NOTES:,})")
            if not isinstance(note, dict):
                raise DawError(f"track {number} note {index} must be an object")
            try:
                pitch = parse_note(note.get("pitch"))
            except ValueError as exc:
                raise DawError(f"track {number} note {index}: {exc}") from exc
            item["notes"].append({"pitch": pitch,
                                  "start": _number(note.get("start"), f"track {number} note {index} start", 0, 1e6, 0.0),
                                  "duration": _number(note.get("duration"), f"track {number} note {index} duration", 1e-3, 1e4, 1.0),
                                  "velocity": int(_number(note.get("velocity"), f"track {number} note {index} velocity", 1, 127, 100))})
        spec["tracks"].append(item)
    if fmt == "hydrogen":
        _drums(raw, spec, parse_drum)
    elif not spec["tracks"]:
        raise DawError("the project needs at least one track")
    return spec


def _drums(raw: dict, spec: dict, parse_drum) -> None:
    instruments = raw.get("instruments") or []
    if not isinstance(instruments, list) or not instruments:
        raise DawError("a Hydrogen song needs \"instruments\": [{\"name\", \"sample\"}] and \"patterns\"")
    names: dict[str, int] = {}
    for number, instrument in enumerate(instruments[:MAX_TRACKS]):
        if not isinstance(instrument, dict) or not str(instrument.get("sample") or "").strip():
            raise DawError(f"instrument {number + 1} needs a name and a sample file")
        name = _text(instrument.get("name"), f"Instrument {number + 1}", 80)
        try:
            midi_note = parse_drum(instrument.get("drum") or name.lower()) if instrument.get("drum") or name else 36 + number
        except ValueError:
            midi_note = 36 + number
        spec["instruments"].append({"name": name, "sample": _text(instrument["sample"], limit=1000),
                                    "volume": _number(instrument.get("volume"), f"instrument {number + 1} volume", 0, 4, 1.0),
                                    "mute": bool(instrument.get("mute")), "midi_note": midi_note})
        names[name.lower()] = number
    bar = spec["time_signature"][0] * 4 / spec["time_signature"][1]
    for number, pattern in enumerate((raw.get("patterns") or [])[:MAX_ITEMS], 1):
        if not isinstance(pattern, dict):
            raise DawError(f"pattern {number} must be an object")
        item = {"name": _text(pattern.get("name"), f"Pattern {number}", 80),
                "length": _number(pattern.get("length"), f"pattern {number} length", 0.25, 64, bar), "hits": []}
        for index, hit in enumerate((pattern.get("hits") or [])[:MAX_NOTES], 1):
            if not isinstance(hit, dict):
                raise DawError(f"pattern {number} hit {index} must be an object")
            which = hit.get("instrument", 0)
            if isinstance(which, str) and not which.strip().isdigit():
                if which.strip().lower() not in names:
                    raise DawError(f"pattern {number} hit {index}: no instrument called {which!r}")
                which = names[which.strip().lower()]
            which = int(_number(which, f"pattern {number} hit {index} instrument", 0, len(spec["instruments"]) - 1))
            velocity = _number(hit.get("velocity"), f"pattern {number} hit {index} velocity", 0, 127, 0.8)
            item["hits"].append({"instrument": which, "velocity": velocity / 127 if velocity > 1 else velocity,
                                 "beat": _number(hit.get("beat"), f"pattern {number} hit {index} beat", 0, item["length"] - 1e-9, 0.0)})
        spec["patterns"].append(item)
    if not spec["patterns"]:
        raise DawError("a Hydrogen song needs at least one pattern")
    known = {p["name"] for p in spec["patterns"]}
    sequence = raw.get("sequence") or [p["name"] for p in spec["patterns"]]
    for name in sequence[:MAX_ITEMS]:
        if str(name) not in known:
            raise DawError(f"sequence names an unknown pattern {name!r}")
        spec["sequence"].append(str(name))
    spec["tags"] = [(int(m["beat"] // bar), m["name"]) for m in spec["markers"]]


def write_project(spec: dict, fmt: str) -> str:
    if fmt == "reaper":
        from engine.formats.musician_files.daw.reaper import write_rpp
        return write_rpp(spec)
    if fmt == "lmms":
        from engine.formats.musician_files.daw.lmms import write_mmp
        return write_mmp(spec)
    from engine.formats.musician_files.daw.hydrogen import write_h2song
    return write_h2song(spec)


def validate(path: Path, spec: dict, fmt: str) -> list[str]:
    """Differences between the written project, read back, and the description ([] = it matches)."""
    from engine.formats.musician_files.daw import read_project

    project = read_project(path)
    problems = []
    if project.tempo is None or abs(project.tempo - spec["tempo"]) > 1e-3:
        problems.append(f"tempo read back {project.tempo} instead of {spec['tempo']:g}")
    if fmt == "hydrogen":
        if len(project.tracks) != len(spec["instruments"]):
            problems.append(f"{len(project.tracks)} instruments read back instead of {len(spec['instruments'])}")
        hits = sum(len(p["hits"]) for p in spec["patterns"])
        if sum(t.notes for t in project.tracks) != hits:
            problems.append(f"{sum(t.notes for t in project.tracks)} hits read back instead of {hits}")
        if len(project.patterns) != len(spec["patterns"]):
            problems.append("the patterns read back differ")
        if len(project.markers) != len(spec["tags"]):
            problems.append("the timeline tags read back differ")
        return problems
    expected_tracks = len(spec["tracks"]) if fmt == "reaper" else \
        sum((1 if t["notes"] or not t["clips"] else 0) + (1 if t["clips"] else 0) for t in spec["tracks"])
    if len(project.tracks) != expected_tracks:
        problems.append(f"{len(project.tracks)} tracks read back instead of {expected_tracks}")
    notes = sum(len(t["notes"]) for t in spec["tracks"])
    if sum(t.notes for t in project.tracks) != notes:
        problems.append(f"{sum(t.notes for t in project.tracks)} notes read back instead of {notes}")
    files = sum(len(t["clips"]) for t in spec["tracks"])
    clips = sum(1 for t in project.tracks for c in t.clips if c.media)
    if clips != files:
        problems.append(f"{clips} audio clips read back instead of {files}")
    if fmt == "reaper" and len(project.markers) != len(spec["markers"]):
        problems.append(f"{len(project.markers)} markers read back instead of {len(spec['markers'])}")
    return problems
