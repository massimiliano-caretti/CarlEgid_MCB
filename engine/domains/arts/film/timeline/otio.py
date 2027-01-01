"""OpenTimelineIO (.otio JSON): written and read back."""

from __future__ import annotations

import json
import re
import urllib.parse
from fractions import Fraction
from pathlib import Path

from engine.domains.arts.film import FilmError
from engine.domains.arts.film.timecode import parse_rate
from engine.domains.arts.film.timeline.model import Clip, Timeline, _clip_name
from engine.domains.arts.film.timeline.xml_editors import _url

# --------------------------------------------------------------------------- #
# OpenTimelineIO (.otio JSON)
# --------------------------------------------------------------------------- #

def _rt(value: int, rate: Fraction) -> dict:
    return {"OTIO_SCHEMA": "RationalTime.1", "rate": float(rate), "value": float(value)}


def _range(start: int, duration: int, rate: Fraction) -> dict:
    return {"OTIO_SCHEMA": "TimeRange.1", "duration": _rt(duration, rate), "start_time": _rt(start, rate)}


def write_otio(timeline: Timeline) -> str:
    rate = timeline.rate
    tracks = []
    for track_name in timeline.tracks():
        children, position = [], 0
        for clip in timeline.on(track_name):
            if clip.record_in > position:
                children.append({"OTIO_SCHEMA": "Gap.1", "name": "", "metadata": {}, "effects": [], "markers": [],
                                 "enabled": True, "source_range": _range(0, clip.record_in - position, rate)})
            children.append({
                "OTIO_SCHEMA": "Clip.2", "name": _clip_name(clip), "metadata": {"carlegid": {"reel": clip.reel}},
                "effects": [], "markers": [], "enabled": True,
                "source_range": _range(clip.src_in, clip.duration, rate),
                "media_references": {"DEFAULT_MEDIA": {
                    "OTIO_SCHEMA": "ExternalReference.1", "name": Path(clip.source).name, "metadata": {},
                    "available_range": None, "available_image_bounds": None, "target_url": _url(clip.source)}},
                "active_media_reference_key": "DEFAULT_MEDIA"})
            position = clip.record_out
        tracks.append({"OTIO_SCHEMA": "Track.1", "name": track_name, "metadata": {}, "effects": [], "markers": [],
                       "enabled": True, "source_range": None, "kind": "Audio" if track_name.startswith("A") else "Video",
                       "children": children})
    data = {"OTIO_SCHEMA": "Timeline.1", "name": timeline.name, "metadata": {},
            "global_start_time": _rt(timeline.start, rate),
            "tracks": {"OTIO_SCHEMA": "Stack.1", "name": "tracks", "metadata": {}, "effects": [], "markers": [],
                       "enabled": True, "source_range": None, "children": tracks}}
    return json.dumps(data, indent=2) + "\n"


def read_otio(text: str) -> Timeline:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise FilmError(f"not an OTIO JSON file: {exc}") from exc
    if not str(data.get("OTIO_SCHEMA", "")).startswith("Timeline."):
        raise FilmError("the OTIO file does not hold a Timeline")
    rate: Fraction | None = None
    timeline = Timeline(name=str(data.get("name") or "OTIO"), rate=Fraction(25))
    counters = {"V": 0, "A": 0}
    for track in (data.get("tracks") or {}).get("children") or []:
        letter = "A" if str(track.get("kind")) == "Audio" else "V"
        counters[letter] += 1
        own = str(track.get("name") or "").upper()
        name = own if re.fullmatch(rf"{letter}\d{{1,2}}", own) else f"{letter}{counters[letter]}"
        position = 0
        for child in track.get("children") or []:
            schema = str(child.get("OTIO_SCHEMA", ""))
            source_range = child.get("source_range") or {}
            duration_rt = source_range.get("duration") or {}
            start_rt = source_range.get("start_time") or {}
            if rate is None and duration_rt.get("rate"):
                rate = parse_rate(duration_rt["rate"])
                timeline.rate = rate
            duration = int(round(float(duration_rt.get("value") or 0)))
            if schema.startswith("Clip."):
                refs = child.get("media_references") or {}
                ref = refs.get(child.get("active_media_reference_key") or "DEFAULT_MEDIA") or \
                    child.get("media_reference") or {}
                url = str(ref.get("target_url") or child.get("name") or "clip")
                if url.startswith("file://"):
                    url = urllib.parse.unquote(urllib.parse.urlparse(url).path)
                src_in = int(round(float(start_rt.get("value") or 0)))
                timeline.clips.append(Clip(url, src_in, src_in + duration, position, name, str(child.get("name") or "")))
            position += duration
    start = data.get("global_start_time") or {}
    timeline.start = int(round(float(start.get("value") or 0)))
    return timeline
