"""
DAW projects: what a project holds, read from six formats, and three of them written.

  model           Project / DawTrack / Clip / Media: tracks (kind, mute, volume, pan, plugins, clips, notes), tempo,
                  time signature, sample rate, markers and regions, the media files used and whether they are found
  reaper.py       Reaper .rpp (text: nested <BLOCK ... > lines): read and written
  ardour.py       Ardour .ardour (XML session, Ardour 2-8 position formats): read
  audacity.py     Audacity .aup3 (SQLite: the project's binary XML document decoded; audio blocks inside the file):
                  read through engine/formats/sqlite's read-only guarded connection
  lmms.py         LMMS .mmp (XML) / .mmpz (the same, zlib-compressed): read and written
  hydrogen.py     Hydrogen .h2song (XML drum machine song): read and written
  ableton.py      Ableton Live .als (gzip-compressed XML): read only
  build.py        the JSON description create_daw_project accepts -> a Reaper / LMMS / Hydrogen project, read back
                  and compared with the description

Media: a path in a project is resolved as the program would (absolute, or relative to the project's folder; Ardour's
interchange/<session>/audiofiles; samples of a program's own library are reported as such, not checked) and only
tested for existence: nothing outside the project file is read. Untrusted input: XML through format_safety.safe_xml
(entity declarations refused), compressed data expanded with a byte cap, SQLite opened read-only with the guard's
authorizer, counts bounded.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

MAX_TRACKS = 2000
MAX_LISTED_TRACKS = 60
MAX_LISTED_MEDIA = 40
MAX_EXPANDED_BYTES = 256 * 1024 * 1024


class DawError(ValueError):
    """A project that cannot be read or written; the text says why."""


def finite_number(value) -> float | None:
    """A number of a project's text (None when absent, not a number, infinite or NaN: "inf" would break int())."""
    try:
        number = float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None
    return number if number is not None and math.isfinite(number) else None


@dataclass
class Clip:
    name: str = ""
    start: float | None = None                 # seconds from the start of the project, when known
    length: float | None = None                # seconds
    media: str = ""                            # the file the clip plays, as the project writes it
    notes: int = 0                             # MIDI / pattern notes in the clip


@dataclass
class DawTrack:
    name: str
    kind: str = "audio"                        # audio | midi | instrument | bus | master | sample | pattern | automation | drum
    muted: bool = False
    volume: float | None = None                # linear gain (1.0 = 0 dB) when the format gives one
    pan: float | None = None                   # -1 (left) .. 1 (right)
    plugins: list[str] = field(default_factory=list)
    clips: list[Clip] = field(default_factory=list)
    instrument: str = ""

    @property
    def notes(self) -> int:
        return sum(c.notes for c in self.clips)


@dataclass
class Media:
    path: str                                  # as written in the project
    status: str = "unknown"                    # found | missing | inside (stored in the project) | library | network
                                               # (a share or URL: never probed) | unknown
    resolved: str = ""


@dataclass
class Project:
    format: str
    title: str = ""
    version: str = ""
    tempo: float | None = None
    time_signature: tuple[int, int] | None = None
    sample_rate: int | None = None
    length: float | None = None                # seconds
    tracks: list[DawTrack] = field(default_factory=list)
    markers: list[tuple[float | None, str, float | None]] = field(default_factory=list)   # (start s, name, end s of a region)
    media: list[Media] = field(default_factory=list)
    patterns: list[str] = field(default_factory=list)       # drum machines and LMMS: pattern names
    details: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def resolve_media(project_dir: Path, raw: str, extra_dirs: list[Path] | None = None, library_prefixes: tuple[str, ...] = ()) -> Media:
    """Whether a referenced file exists (absolute, next to the project, or in the extra folders); never read."""
    text = (raw or "").strip()
    if not text:
        return Media(raw, "unknown")
    for prefix in library_prefixes:
        if text.lower().startswith(prefix):
            return Media(raw, "library")
    if text.startswith(("\\\\", "//")) or "://" in text[:12]:
        # a network share or a URL: never probed (on Windows, testing \\host\share would open an SMB connection to a
        # host the project file names and send the user's credentials to it)
        return Media(raw, "network")
    candidate = Path(text.replace("\\", "/")) if not (len(text) > 2 and text[1] == ":") else None
    if candidate is None:                       # a Windows drive path on another computer
        return Media(raw, "missing", text)
    try:
        places = [candidate] if candidate.is_absolute() else [project_dir / candidate] + [d / candidate for d in extra_dirs or []]
        for place in places:
            if place.is_file():
                return Media(raw, "found", str(place))
        return Media(raw, "missing", str(places[0]))
    except (OSError, ValueError):
        return Media(raw, "unknown")


def collect_media(project: Project, project_dir: Path, extra_dirs: list[Path] | None = None,
                  library_prefixes: tuple[str, ...] = ()) -> None:
    seen: dict[str, Media] = {m.path: m for m in project.media}
    for track in project.tracks:
        for clip in track.clips:
            if clip.media and clip.media not in seen:
                seen[clip.media] = resolve_media(project_dir, clip.media, extra_dirs, library_prefixes)
    project.media = list(seen.values())


def read_project(path: Path) -> Project:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".rpp":
        from engine.formats.musician_files.daw.reaper import read_rpp
        return read_rpp(path)
    if suffix == ".ardour":
        from engine.formats.musician_files.daw.ardour import read_ardour
        return read_ardour(path)
    if suffix == ".aup3":
        from engine.formats.musician_files.daw.audacity import read_aup3
        return read_aup3(path)
    if suffix in (".mmp", ".mmpz"):
        from engine.formats.musician_files.daw.lmms import read_lmms
        return read_lmms(path)
    if suffix == ".h2song":
        from engine.formats.musician_files.daw.hydrogen import read_h2song
        return read_h2song(path)
    if suffix == ".als":
        from engine.formats.musician_files.daw.ableton import read_als
        return read_als(path)
    raise DawError(f"{path.name} is not a known DAW project (.rpp, .ardour, .aup3, .mmp, .mmpz, .h2song, .als)")


def _time(seconds: float | None) -> str:
    if seconds is None or not math.isfinite(seconds):
        return "?"
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


def _db(volume: float | None) -> str:
    if volume is None:
        return ""
    if volume <= 0:
        return "-inf dB"
    return f"{20 * math.log10(volume):+.1f} dB"


def describe_project(project: Project, name: str) -> str:
    lines = [f"{project.format} project {name}" + (f" (version {project.version})" if project.version else "")]
    if project.title and project.title != Path(name).stem:
        lines.append(f"Title: {project.title}")
    facts = []
    if project.tempo:
        facts.append(f"tempo {project.tempo:g} bpm")
    if project.time_signature:
        facts.append(f"time {project.time_signature[0]}/{project.time_signature[1]}")
    if project.sample_rate:
        facts.append(f"sample rate {project.sample_rate} Hz")
    if project.length:
        facts.append(f"length {_time(project.length)}")
    facts += [f"{k} {v}" for k, v in project.details.items() if v]
    if facts:
        lines.append("Details: " + ", ".join(facts))
    lines.append(f"Tracks ({len(project.tracks)}):")
    for track in project.tracks[:MAX_LISTED_TRACKS]:
        bits = [track.kind]
        if track.instrument:
            bits.append(f"instrument {track.instrument}")
        if track.muted:
            bits.append("muted")
        if track.volume is not None and abs(track.volume - 1.0) > 1e-3:
            bits.append(_db(track.volume))
        if track.pan:
            bits.append(f"pan {track.pan:+.2f}")
        if track.clips:
            bits.append(f"{len(track.clips)} clip(s)")
        if track.notes:
            bits.append(f"{track.notes} notes")
        if track.plugins:
            bits.append("plugins: " + ", ".join(track.plugins[:12]) + (" ..." if len(track.plugins) > 12 else ""))
        lines.append(f"- {track.name}: " + "; ".join(bits))
    if len(project.tracks) > MAX_LISTED_TRACKS:
        lines.append(f"(and {len(project.tracks) - MAX_LISTED_TRACKS} more tracks)")
    plugins = sorted({p for t in project.tracks for p in t.plugins})
    if plugins:
        lines.append(f"Plugins used ({len(plugins)}): " + ", ".join(plugins[:40]) + (" ..." if len(plugins) > 40 else ""))
    if project.patterns:
        lines.append(f"Patterns ({len(project.patterns)}): " + ", ".join(project.patterns[:30]))
    if project.markers:
        lines.append(f"Markers ({len(project.markers)}): " + "; ".join(
            f"{_time(start)} {label}" + (f" (region to {_time(end)})" if end is not None else "")
            for start, label, end in project.markers[:30]))
    if project.media:
        missing = [m for m in project.media if m.status == "missing"]
        lines.append(f"Media files ({len(project.media)}, {len(missing)} missing):")
        for media in project.media[:MAX_LISTED_MEDIA]:
            lines.append(f"- {media.path}: {media.status}")
        if len(project.media) > MAX_LISTED_MEDIA:
            lines.append(f"(and {len(project.media) - MAX_LISTED_MEDIA} more)")
    if project.warnings:
        lines.append("Notes on reading: " + "; ".join(project.warnings[:8]))
    return "\n".join(lines)


def short_description(project: Project) -> str:
    pieces = [f"{project.format} project"]
    if project.title:
        pieces.append(f'"{project.title}"')
    pieces.append(f"{len(project.tracks)} tracks")
    if project.tempo:
        pieces.append(f"{project.tempo:g} bpm")
    if project.length:
        pieces.append(_time(project.length))
    if project.markers:
        pieces.append(f"{len(project.markers)} markers")
    plugins = {p for t in project.tracks for p in t.plugins}
    if plugins:
        pieces.append(f"{len(plugins)} plugins")
    if project.media:
        missing = sum(1 for m in project.media if m.status == "missing")
        pieces.append(f"{len(project.media)} media files" + (f" ({missing} missing)" if missing else ""))
    return ", ".join(pieces)


EXPANDS = "the compressed project expands beyond {limit:,} bytes"


def bounded_gunzip(data: bytes, limit: int = MAX_EXPANDED_BYTES) -> bytes:
    from engine.formats.common.budget import bounded_inflate as inflate

    return inflate(data, limit, DawError, EXPANDS, gzip=True)


def bounded_inflate(data: bytes, limit: int = MAX_EXPANDED_BYTES) -> bytes:
    from engine.formats.common.budget import bounded_inflate as inflate

    return inflate(data, limit, DawError, EXPANDS)


def xml_root(data: bytes, what: str):
    from xml.etree import ElementTree

    from engine.formats.common.safety import safe_xml

    try:
        return safe_xml(data)
    except ElementTree.ParseError as exc:
        raise DawError(f"{what} is not well-formed XML: {exc}") from exc


__all__ = ["Clip", "DawError", "DawTrack", "Media", "Project", "describe_project", "read_project", "short_description"]
