"""The edit as data: Clip, Timeline, build from clip dicts, overlap check, timecodes."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from engine.domains.arts.film import FilmError
from engine.domains.arts.film.timecode import frames_to_tc, parse_rate, to_frames

MAX_CLIPS = 5000
FORMATS = ("edl", "fcpxml", "xmeml", "otio", "mlt", "aaf")
SUFFIXES = {"edl": ".edl", "fcpxml": ".fcpxml", "xmeml": ".xml", "otio": ".otio", "mlt": ".mlt", "aaf": ".aaf"}
EDL_EVENT = re.compile(r"^\s*(\d{1,6})\s+(\S+)\s+(\S+)\s+(C|D|W\d+|K\s*\w*)\s+(?:(\d+)\s+)?"
                       r"(\d\d[:;.]\d\d[:;.]\d\d[:;.,]\d\d)\s+(\d\d[:;.]\d\d[:;.]\d\d[:;.,]\d\d)\s+"
                       r"(\d\d[:;.]\d\d[:;.]\d\d[:;.,]\d\d)\s+(\d\d[:;.]\d\d[:;.]\d\d[:;.,]\d\d)\s*$")


@dataclass
class Clip:
    source: str                      # media path (or a name when unknown)
    src_in: int                      # frames, inclusive
    src_out: int                     # frames, exclusive
    record_in: int = 0               # frames from the timeline start
    track: str = "V1"                # V1, V2... A1, A2...
    name: str = ""
    reel: str = ""
    audio: bool = True               # a video clip carries its own sound

    @property
    def duration(self) -> int:
        return self.src_out - self.src_in

    @property
    def record_out(self) -> int:
        return self.record_in + self.duration

    @property
    def is_audio(self) -> bool:
        return self.track.upper().startswith("A")


@dataclass
class Timeline:
    name: str
    rate: Fraction
    clips: list[Clip] = field(default_factory=list)
    drop: bool = False
    start: int = 0                   # record timecode of the first frame (EDLs usually 01:00:00:00)
    width: int = 1920
    height: int = 1080

    @property
    def duration(self) -> int:
        return max((c.record_out for c in self.clips), default=0)

    def tracks(self) -> list[str]:
        names = sorted({c.track for c in self.clips}, key=lambda t: (t[0].upper() != "V", t))
        return names or ["V1"]

    def on(self, track: str) -> list[Clip]:
        return sorted((c for c in self.clips if c.track == track), key=lambda c: c.record_in)

    def summary(self) -> dict:
        return {"name": self.name, "fps": float(self.rate), "drop_frame": self.drop, "clips": len(self.clips),
                "tracks": {t: len(self.on(t)) for t in self.tracks()},
                "duration": frames_to_tc(self.duration, self.rate, self.drop),
                "duration_s": round(float(Fraction(self.duration) / self.rate), 3)}


def _clip_name(clip: Clip) -> str:
    return clip.name or Path(clip.source).name or "clip"


def build(clips: list[dict], rate, name: str = "CarlEgid cut", start="01:00:00:00", drop: bool = False,
          width: int = 1920, height: int = 1080) -> Timeline:
    """Clips [{source, in, out, track?, record_in?, name?, audio?}]: in / out as timecode, '120f' or seconds; a clip
    without record_in follows the previous one on its track."""
    rate = parse_rate(rate)
    if not clips:
        raise FilmError("give the clips: [{source, in, out}]")
    if len(clips) > MAX_CLIPS:
        raise FilmError(f"at most {MAX_CLIPS} clips")
    timeline = Timeline(name=name or "CarlEgid cut", rate=rate, drop=drop, width=int(width), height=int(height),
                        start=to_frames(start, rate) if start not in (None, "") else 0)
    ends: dict[str, int] = {}
    for index, raw in enumerate(clips, 1):
        if not isinstance(raw, dict) or not raw.get("source"):
            raise FilmError(f"clip {index}: a source is needed")
        src_in = to_frames(raw.get("in", 0), rate)
        if raw.get("out") in (None, "") and raw.get("duration") in (None, ""):
            raise FilmError(f"clip {index}: give out or duration")
        src_out = to_frames(raw["out"], rate) if raw.get("out") not in (None, "") else \
            src_in + to_frames(raw["duration"], rate)
        if src_out <= src_in:
            raise FilmError(f"clip {index}: the out point must come after the in point")
        track = str(raw.get("track") or "V1").upper()
        if not re.fullmatch(r"[VA]\d{1,2}", track):
            raise FilmError(f"clip {index}: track must be V1, V2... or A1, A2...")
        record_in = to_frames(raw["record_in"], rate) if raw.get("record_in") not in (None, "") else ends.get(track, 0)
        clip = Clip(str(raw["source"]), src_in, src_out, record_in, track, str(raw.get("name") or ""),
                    str(raw.get("reel") or ""), bool(raw.get("audio", True)))
        ends[track] = max(ends.get(track, 0), clip.record_out)
        timeline.clips.append(clip)
    overlaps = check_overlaps(timeline)
    if overlaps:
        raise FilmError("clips overlap on a track: " + "; ".join(overlaps[:5]))
    return timeline


def check_overlaps(timeline: Timeline) -> list[str]:
    problems = []
    for track in timeline.tracks():
        clips = timeline.on(track)
        for previous, clip in zip(clips, clips[1:]):
            if clip.record_in < previous.record_out:
                problems.append(f"{track}: {_clip_name(clip)} starts before {_clip_name(previous)} ends")
    return problems


def _tc(frames: int, timeline: Timeline) -> str:
    return frames_to_tc(frames, timeline.rate, timeline.drop)
