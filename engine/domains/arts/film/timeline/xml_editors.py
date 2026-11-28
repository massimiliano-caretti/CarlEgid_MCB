"""The editors' XML exchange: FCPXML 1.10 (written and read back) and Premiere XML (xmeml, written)."""

from __future__ import annotations

import urllib.parse
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

from engine.domains.arts.film import FilmError
from engine.domains.arts.film.timecode import nominal
from engine.domains.arts.film.timeline.model import Clip, Timeline, _clip_name

# --------------------------------------------------------------------------- #
# FCPXML 1.10
# --------------------------------------------------------------------------- #

def _seconds_text(frames: int, rate: Fraction) -> str:
    value = Fraction(frames) / rate
    return f"{value.numerator}s" if value.denominator == 1 else f"{value.numerator}/{value.denominator}s"


def _url(source: str) -> str:
    path = Path(source)
    return path.resolve().as_uri() if path.is_absolute() or path.exists() else urllib.parse.quote(source)


def write_fcpxml(timeline: Timeline) -> str:
    rate = timeline.rate
    root = ET.Element("fcpxml", version="1.10")
    resources = ET.SubElement(root, "resources")
    frame = Fraction(1) / rate
    ET.SubElement(resources, "format", id="r1", name=f"FFVideoFormat{timeline.height}p{nominal(rate)}",
                  frameDuration=f"{frame.numerator}/{frame.denominator}s", width=str(timeline.width),
                  height=str(timeline.height))
    assets: dict[str, str] = {}
    for clip in timeline.clips:
        if clip.source not in assets:
            asset_id = f"r{len(assets) + 2}"
            assets[clip.source] = asset_id
            longest = max(c.src_out for c in timeline.clips if c.source == clip.source)
            asset = ET.SubElement(resources, "asset", id=asset_id, name=Path(clip.source).stem, start="0s",
                                  duration=_seconds_text(longest, rate), hasVideo="0" if clip.is_audio else "1",
                                  hasAudio="1", format="r1")
            ET.SubElement(asset, "media-rep", kind="original-media", src=_url(clip.source))
    event = ET.SubElement(ET.SubElement(root, "library"), "event", name=timeline.name)
    project = ET.SubElement(event, "project", name=timeline.name)
    sequence = ET.SubElement(project, "sequence", format="r1", tcStart=_seconds_text(timeline.start, rate),
                             tcFormat="DF" if timeline.drop else "NDF", duration=_seconds_text(timeline.duration, rate))
    spine = ET.SubElement(sequence, "spine")
    # primary storyline: the first video track with gaps; everything else connected to the element under it
    primary = timeline.tracks()[0]
    placed: list[tuple[int, int, ET.Element, int]] = []           # (offset, duration, element, start)
    position = 0
    for clip in timeline.on(primary):
        if clip.record_in > position:
            gap = ET.SubElement(spine, "gap", name="Gap", offset=_seconds_text(position, rate), start="0s",
                                duration=_seconds_text(clip.record_in - position, rate))
            placed.append((position, clip.record_in - position, gap, 0))
        element = ET.SubElement(spine, "asset-clip", ref=assets[clip.source], name=_clip_name(clip),
                                offset=_seconds_text(clip.record_in, rate), start=_seconds_text(clip.src_in, rate),
                                duration=_seconds_text(clip.duration, rate))
        placed.append((clip.record_in, clip.duration, element, clip.src_in))
        position = clip.record_out
    if position < timeline.duration:
        gap = ET.SubElement(spine, "gap", name="Gap", offset=_seconds_text(position, rate), start="0s",
                            duration=_seconds_text(timeline.duration - position, rate))
        placed.append((position, timeline.duration - position, gap, 0))
    lanes: dict[str, int] = {}
    for track in timeline.tracks()[1:]:
        lanes[track] = (int(track[1:]) - 1 if track.startswith("V") else -int(track[1:])) or 1
        for clip in timeline.on(track):
            parent = next(((o, d, e, s) for o, d, e, s in placed if o <= clip.record_in < o + d), placed[-1])
            offset = parent[3] + clip.record_in - parent[0]
            ET.SubElement(parent[2], "asset-clip", ref=assets[clip.source], name=_clip_name(clip),
                          lane=str(lanes[track]), offset=_seconds_text(offset, rate),
                          start=_seconds_text(clip.src_in, rate), duration=_seconds_text(clip.duration, rate))
    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n' + ET.tostring(root, encoding="unicode") + "\n"


def _seconds_value(text: str | None) -> Fraction:
    text = str(text or "0s").strip().rstrip("s")
    if "/" in text:
        top, _, bottom = text.partition("/")
        return Fraction(int(top), int(bottom))
    return Fraction(text or "0")


def read_fcpxml(data: bytes) -> Timeline:
    root = _safe_xml(data, "FCPXML")
    if root.tag != "fcpxml":
        raise FilmError("not an FCPXML file (no <fcpxml> root)")
    formats = {f.get("id"): f for f in root.iter("format")}
    assets = {}
    for asset in root.iter("asset"):
        rep = asset.find("media-rep")
        source = (rep.get("src") if rep is not None else asset.get("src")) or asset.get("name") or ""
        if source.startswith("file://"):
            source = urllib.parse.unquote(urllib.parse.urlparse(source).path)
        assets[asset.get("id")] = source
    sequence = next(root.iter("sequence"), None)
    if sequence is None:
        raise FilmError("the FCPXML holds no sequence")
    fmt = formats.get(sequence.get("format"))
    frame = _seconds_value(fmt.get("frameDuration")) if fmt is not None and fmt.get("frameDuration") else Fraction(1, 25)
    rate = Fraction(1) / frame
    timeline = Timeline(name=next((p.get("name") for p in root.iter("project")), "FCPXML") or "FCPXML", rate=rate,
                        drop=sequence.get("tcFormat") == "DF",
                        start=int(round(_seconds_value(sequence.get("tcStart")) * rate)))
    if fmt is not None:
        timeline.width = int(fmt.get("width") or 1920)
        timeline.height = int(fmt.get("height") or 1080)
    spine = sequence.find("spine")
    if spine is None:
        return timeline
    for element in spine:
        offset = _seconds_value(element.get("offset"))
        start = _seconds_value(element.get("start"))
        if element.tag in ("asset-clip", "clip", "video", "audio"):
            _fcp_clip(timeline, element, assets, offset, "V1")
        for child in element:
            if child.tag in ("asset-clip", "clip", "video", "audio") and child.get("lane"):
                lane = int(child.get("lane"))
                position = offset + _seconds_value(child.get("offset")) - start
                _fcp_clip(timeline, child, assets, position, f"V{lane + 1}" if lane > 0 else f"A{-lane}")
    return timeline


def _fcp_clip(timeline: Timeline, element, assets: dict, offset: Fraction, track: str) -> None:
    rate = timeline.rate
    start = _seconds_value(element.get("start"))
    duration = _seconds_value(element.get("duration"))
    source = assets.get(element.get("ref"), element.get("name") or "clip")
    src_in = int(round(start * rate))
    timeline.clips.append(Clip(source, src_in, src_in + int(round(duration * rate)), int(round(offset * rate)), track,
                               element.get("name") or ""))


def _safe_xml(data: bytes, what: str):
    from engine.formats.common.safety import UnsafeDocument, safe_xml

    try:
        return safe_xml(data)
    except UnsafeDocument as exc:
        raise FilmError(f"{what} refused: {exc}") from exc
    except ET.ParseError as exc:
        raise FilmError(f"not a valid {what} file: {exc}") from exc


# --------------------------------------------------------------------------- #
# Premiere XML (xmeml)
# --------------------------------------------------------------------------- #

def _xmeml_rate(parent, rate: Fraction) -> None:
    node = ET.SubElement(parent, "rate")
    ET.SubElement(node, "timebase").text = str(nominal(rate))
    ET.SubElement(node, "ntsc").text = "TRUE" if rate.denominator == 1001 else "FALSE"


def write_xmeml(timeline: Timeline) -> str:
    rate = timeline.rate
    root = ET.Element("xmeml", version="4")
    sequence = ET.SubElement(root, "sequence", id="sequence-1")
    ET.SubElement(sequence, "name").text = timeline.name
    ET.SubElement(sequence, "duration").text = str(timeline.duration)
    _xmeml_rate(sequence, rate)
    code = ET.SubElement(sequence, "timecode")
    _xmeml_rate(code, rate)
    ET.SubElement(code, "frame").text = str(timeline.start)
    ET.SubElement(code, "displayformat").text = "DF" if timeline.drop else "NDF"
    media = ET.SubElement(sequence, "media")
    video = ET.SubElement(media, "video")
    sample = ET.SubElement(ET.SubElement(video, "format"), "samplecharacteristics")
    ET.SubElement(sample, "width").text = str(timeline.width)
    ET.SubElement(sample, "height").text = str(timeline.height)
    audio = ET.SubElement(media, "audio")
    files: dict[str, str] = {}
    number = 0
    for track_name in timeline.tracks():
        track = ET.SubElement(audio if track_name.startswith("A") else video, "track")
        for clip in timeline.on(track_name):
            number += 1
            item = ET.SubElement(track, "clipitem", id=f"clipitem-{number}")
            ET.SubElement(item, "name").text = _clip_name(clip)
            ET.SubElement(item, "duration").text = str(clip.src_out)
            _xmeml_rate(item, rate)
            ET.SubElement(item, "start").text = str(clip.record_in)
            ET.SubElement(item, "end").text = str(clip.record_out)
            ET.SubElement(item, "in").text = str(clip.src_in)
            ET.SubElement(item, "out").text = str(clip.src_out)
            if clip.source in files:
                ET.SubElement(item, "file", id=files[clip.source])
            else:
                files[clip.source] = f"file-{len(files) + 1}"
                node = ET.SubElement(item, "file", id=files[clip.source])
                ET.SubElement(node, "name").text = Path(clip.source).name
                ET.SubElement(node, "pathurl").text = _url(clip.source)
                _xmeml_rate(node, rate)
    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n' + ET.tostring(root, encoding="unicode") + "\n"
