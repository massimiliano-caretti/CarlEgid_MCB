"""MLT XML (Shotcut / Kdenlive / melt): written and read back."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from fractions import Fraction

from engine.domains.arts.film import FilmError
from engine.domains.arts.film.mlt_tracks import mlt_tracks
from engine.domains.arts.film.timeline.model import Clip, Timeline
from engine.domains.arts.film.timeline.xml_editors import _safe_xml

# --------------------------------------------------------------------------- #
# MLT XML (Shotcut / Kdenlive / melt)
# --------------------------------------------------------------------------- #

def write_mlt(timeline: Timeline) -> str:
    rate = timeline.rate
    root = ET.Element("mlt", LC_NUMERIC="C", version="7.0.0", title=timeline.name, producer="main_bin")
    ET.SubElement(root, "profile", description=f"{timeline.width}x{timeline.height} {float(rate):.3f} fps",
                  width=str(timeline.width), height=str(timeline.height), progressive="1", sample_aspect_num="1",
                  sample_aspect_den="1", display_aspect_num=str(timeline.width), display_aspect_den=str(timeline.height),
                  frame_rate_num=str(rate.numerator), frame_rate_den=str(rate.denominator), colorspace="709")
    producers: dict[str, str] = {}
    for clip in timeline.clips:
        if clip.source not in producers:
            producers[clip.source] = f"producer{len(producers)}"
            producer = ET.SubElement(root, "producer", id=producers[clip.source])
            ET.SubElement(producer, "property", name="resource").text = clip.source
            ET.SubElement(producer, "property", name="mlt_service").text = "avformat"
    playlists = []
    for index, track_name in enumerate(timeline.tracks()):
        playlist = ET.SubElement(root, "playlist", id=f"playlist{index}")
        ET.SubElement(playlist, "property", name="shotcut:name").text = track_name
        if track_name.startswith("A"):
            ET.SubElement(playlist, "property", name="shotcut:audio").text = "1"
        position = 0
        for clip in timeline.on(track_name):
            if clip.record_in > position:
                ET.SubElement(playlist, "blank", length=str(clip.record_in - position))
            ET.SubElement(playlist, "entry", producer=producers[clip.source], **{"in": str(clip.src_in),
                                                                                  "out": str(clip.src_out - 1)})
            position = clip.record_out
        playlists.append((playlist.get("id"), track_name))
    tractor = ET.SubElement(root, "tractor", id="tractor0", title=timeline.name)
    multitrack = ET.SubElement(tractor, "multitrack")
    for playlist_id, track_name in playlists:
        attributes = {"producer": playlist_id}
        if track_name.startswith("A"):
            attributes["hide"] = "video"
        ET.SubElement(multitrack, "track", attributes)
    for index in range(1, len(playlists)):
        transition = ET.SubElement(tractor, "transition", id=f"mix{index}")
        ET.SubElement(transition, "property", name="a_track").text = "0"
        ET.SubElement(transition, "property", name="b_track").text = str(index)
        ET.SubElement(transition, "property", name="mlt_service").text = "mix"
        ET.SubElement(transition, "property", name="always_active").text = "1"
        ET.SubElement(transition, "property", name="sum").text = "1"
    ET.indent(root)
    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def read_mlt(data: bytes) -> Timeline:
    root = _safe_xml(data, "MLT")
    if root.tag != "mlt":
        raise FilmError("not an MLT file (no <mlt> root)")
    profile = root.find("profile")
    rate = Fraction(int(profile.get("frame_rate_num")), int(profile.get("frame_rate_den"))) \
        if profile is not None and profile.get("frame_rate_num") else Fraction(25)
    timeline = Timeline(name=root.get("title") or "MLT", rate=rate)
    if profile is not None:
        timeline.width = int(profile.get("width") or 1920)
        timeline.height = int(profile.get("height") or 1080)
    resources = {}
    for producer in [*root.iter("producer"), *root.iter("chain")]:
        resource = next((p.text for p in producer.findall("property") if p.get("name") == "resource"), "")
        resources[producer.get("id")] = resource or producer.get("id")
    playlists = {p.get("id"): p for p in root.iter("playlist")}
    counters = {"V": 0, "A": 0}
    for lanes, properties in mlt_tracks(root, playlists):          # Kdenlive's nested tractors (review 2026-10-29)
        is_audio = any(p.get("name") in ("shotcut:audio", "kdenlive:audio_track") and (p.text or "") == "1"
                       for p in properties)
        letter = "A" if is_audio else "V"
        counters[letter] += 1
        own = next((str(p.text or "").upper() for p in properties if p.get("name") == "shotcut:name"), "")
        name = own if re.fullmatch(rf"{letter}\d{{1,2}}", own) else f"{letter}{counters[letter]}"
        for playlist in lanes:
            position = 0
            for child in playlist:
                if child.tag == "blank":
                    position += int(child.get("length") or 0)
                elif child.tag == "entry":
                    src_in, src_out = int(child.get("in") or 0), int(child.get("out") or 0) + 1
                    timeline.clips.append(Clip(resources.get(child.get("producer"), "clip"), src_in, src_out,
                                               position, name))
                    position += src_out - src_in
    return timeline
