"""
LMMS projects: .mmp (XML) and .mmpz (the same XML compressed by Qt: a 4-byte big-endian length, then zlib).

Read: head (bpm, time signature, master volume), the song's tracks (type 0 instrument with its instrument plugin,
volume, pan and the FX chain's effects; 1 beat / bassline with its patterns; 2 sample track with its sample clips;
5 / 6 automation), the patterns and their notes (192 ticks per 4/4 bar = 48 per quarter note), the samples used
(sample clips' src, AudioFileProcessor's src; "factorysample:" and bare relative paths belong to LMMS's sample
library and are not checked), VST instruments (vestige plugin) and LADSPA effects by their file / plugin names.

Write: a project from build.py's description: TripleOscillator instrument tracks with one pattern of the notes
(LMMS key = MIDI note - 12: key 57 is A4) and sample tracks with one clip per audio clip.
"""

from __future__ import annotations

import struct
from pathlib import Path
from xml.sax.saxutils import quoteattr

from engine.formats.musician_files.daw import (
    Clip, DawError, DawTrack, MAX_EXPANDED_BYTES, Project, bounded_inflate, collect_media, finite_number, xml_root,
)

TICKS_PER_BEAT = 48
TRACK_KINDS = {"0": "instrument", "1": "pattern", "2": "sample", "5": "automation", "6": "automation"}
LIBRARY = ("factorysample:", "factorysamples/", "drums/", "basses/", "instruments/", "effects/", "misc/", "bassloops/",
           "beats/", "latin/", "shapes/", "waveforms/", "stringsnpads/")


def load_xml(path: Path) -> bytes:
    data = Path(path).read_bytes()
    if Path(path).suffix.lower() == ".mmpz":
        if len(data) < 4:
            raise DawError("the .mmpz file ends early")
        expected = struct.unpack(">I", data[:4])[0]
        if expected > MAX_EXPANDED_BYTES:
            raise DawError(f"the .mmpz file expands to {expected:,} bytes (limit {MAX_EXPANDED_BYTES:,})")
        data = bounded_inflate(data[4:])
    return data


def _float(value: str | None) -> float | None:
    return finite_number(value)


def read_lmms(path: Path) -> Project:
    path = Path(path)
    root = xml_root(load_xml(path), path.name)
    if root.tag != "lmms-project":
        raise DawError(f"not an LMMS project (root <{root.tag}>)")
    head = root.find("head")
    project = Project("LMMS", path.stem, root.get("creatorversion") or root.get("version", ""))
    beat_seconds = 0.5
    if head is not None:
        project.tempo = _float(head.get("bpm") or (head.find("bpm").get("value") if head.find("bpm") is not None else None))
        top, bottom = _float(head.get("timesig_numerator")), _float(head.get("timesig_denominator"))
        if top and bottom:
            project.time_signature = (int(top), int(bottom))
        if project.tempo:
            beat_seconds = 60.0 / project.tempo
    container = root.find("song/trackcontainer")
    end = 0.0
    for element in (container.findall("track") if container is not None else []):
        kind = TRACK_KINDS.get(element.get("type", "0"), "other")
        track = DawTrack(element.get("name", "Track"), kind, element.get("muted") == "1")
        instrument_track = element.find("instrumenttrack")
        if instrument_track is not None:
            volume = _float(instrument_track.get("vol"))
            track.volume = volume / 100 if volume is not None else None
            pan = _float(instrument_track.get("pan"))
            track.pan = pan / 100 if pan is not None else None
            instrument = instrument_track.find("instrument")
            if instrument is not None:
                track.instrument = instrument.get("name", "")
                vestige = instrument.find("vestige")
                if vestige is not None and vestige.get("plugin"):
                    track.plugins.append(Path(vestige.get("plugin").replace("\\", "/")).name)
                processor = instrument.find("audiofileprocessor")
                if processor is not None and processor.get("src"):
                    track.clips.append(Clip("sample", None, None, processor.get("src")))
        sample_track = element.find("sampletrack")
        if sample_track is not None:
            volume = _float(sample_track.get("vol"))
            track.volume = volume / 100 if volume is not None else None
            pan = _float(sample_track.get("pan"))
            track.pan = pan / 100 if pan is not None else None
        for effect in element.iter("effect"):
            name = effect.get("name", "")
            label = name
            for attribute in effect.iter("attribute"):
                if attribute.get("name") == "plugin" and attribute.get("value"):
                    label = f"{name}: {attribute.get('value')}"
            if label:
                track.plugins.append(label)
        for pattern in element.findall("pattern") + element.findall("midiclip"):
            start = (_float(pattern.get("pos")) or 0) / TICKS_PER_BEAT * beat_seconds
            notes = pattern.findall("note")
            length = max([(_float(n.get("pos")) or 0) + max(0.0, _float(n.get("len")) or 0) for n in notes] or [0])
            clip = Clip(pattern.get("name", ""), start, length / TICKS_PER_BEAT * beat_seconds, "", len(notes))
            track.clips.append(clip)
            end = max(end, start + (clip.length or 0))
            if kind == "pattern" or pattern.get("name"):
                project.patterns.append(pattern.get("name") or f"{track.name} pattern")
        for sample in element.findall("sampletco") + element.findall("sampleclip"):
            start = (_float(sample.get("pos")) or 0) / TICKS_PER_BEAT * beat_seconds
            length = (_float(sample.get("len")) or 0) / TICKS_PER_BEAT * beat_seconds
            track.clips.append(Clip("", start, length, sample.get("src", "")))
            end = max(end, start + length)
        project.tracks.append(track)
    for effect in root.iterfind("song/fxmixer//effect"):
        project.details.setdefault("mixer effects", "")
        project.details["mixer effects"] = (project.details["mixer effects"] + ", " + effect.get("name", "")).strip(", ")[:200]
    project.length = end or None
    collect_media(project, path.parent, library_prefixes=LIBRARY)
    for media in project.media:                      # a bare relative name is LMMS's sample library
        if media.status == "missing" and "/" not in media.path.replace("\\", "/").lstrip("./") and not Path(media.path).is_absolute():
            media.status = "library"
    return project


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def write_mmp(spec: dict) -> str:
    numerator, denominator = spec["time_signature"]
    out = ['<?xml version="1.0"?>', '<!DOCTYPE lmms-project>',
           '<lmms-project version="1.0" creator="CarlEgid" creatorversion="1.2" type="song">',
           f'  <head bpm="{spec["tempo"]:g}" timesig_numerator="{numerator}" timesig_denominator="{denominator}" '
           'mastervol="100" masterpitch="0"/>', "  <song>", '    <trackcontainer type="song">']
    for track in spec["tracks"]:
        name = quoteattr(track["name"])
        muted = 1 if track["mute"] else 0
        volume = round(track["volume"] * 100)
        pan = round(track["pan"] * 100)
        if track["notes"] or not track["clips"]:
            out += [f'      <track type="0" name={name} muted="{muted}" solo="0">',
                    f'        <instrumenttrack vol="{volume}" pan="{pan}" pitch="0" basenote="57" pitchrange="1" fxch="0">',
                    '          <instrument name="tripleoscillator"><tripleoscillator/></instrument>',
                    '          <fxchain enabled="0" numofeffects="0"/>', "        </instrumenttrack>"]
            if track["notes"]:
                last = max(n["start"] + n["duration"] for n in track["notes"])
                bars = max(1, int(-(-last // (numerator * 4 / denominator))))
                length = int(bars * numerator * 4 / denominator * TICKS_PER_BEAT)
                out.append(f'        <pattern pos="0" len="{length}" name={name} muted="0" steps="16" type="1">')
                for note in track["notes"]:
                    out.append(f'          <note pos="{round(note["start"] * TICKS_PER_BEAT)}" '
                               f'len="{max(1, round(note["duration"] * TICKS_PER_BEAT))}" key="{note["pitch"] - 12}" '
                               f'vol="{round(note["velocity"] / 127 * 100)}" pan="0"/>')
                out.append("        </pattern>")
            out.append("      </track>")
        if track["clips"]:
            out += [f'      <track type="2" name={quoteattr(track["name"] + (" audio" if track["notes"] else ""))} '
                    f'muted="{muted}" solo="0">', f'        <sampletrack vol="{volume}" pan="{pan}"/>']
            for clip in track["clips"]:
                out.append(f'        <sampletco pos="{round(clip["start"] * TICKS_PER_BEAT)}" '
                           f'len="{round(clip["length"] * TICKS_PER_BEAT)}" src={quoteattr(clip["file"])} muted="0"/>')
            out.append("      </track>")
    out += ["    </trackcontainer>", "  </song>", "</lmms-project>"]
    return "\n".join(out) + "\n"
