"""
Ableton Live sets (.als): gzip-compressed XML, read only.

Read: the Creator (Live version), the tracks of LiveSet/Tracks (audio, MIDI, return, group) with their name
(UserName, else EffectiveName), mute (the mixer's Speaker off), volume, devices (native devices by their element
name, plugins by their VST / VST3 / AU name), clips (audio clips with the sample they play: Path in Live 11+,
RelativePath + Name before; MIDI clips with their number of notes; arrangement and session clips), the tempo and time
signature of the main / master track, and the arrangement's locators (time in beats -> seconds).
"""

from __future__ import annotations

from pathlib import Path

from engine.formats.musician_files.daw import Clip, DawError, DawTrack, Project, bounded_gunzip, collect_media, finite_number, xml_root

TRACK_KINDS = {"AudioTrack": "audio", "MidiTrack": "midi", "ReturnTrack": "bus", "GroupTrack": "group"}


def _value(element, path: str) -> str:
    found = element.find(path) if element is not None else None
    return found.get("Value", "") if found is not None else ""


def _float(text: str) -> float | None:
    return finite_number(text)


def _devices(track) -> list[str]:
    names = []
    for devices in track.iter("Devices"):
        for device in devices:
            if device.tag in ("PluginDevice", "AuPluginDevice"):
                info = device.find("PluginDesc")
                label = ""
                if info is not None:
                    for child in info:
                        label = _value(child, "PlugName") or _value(child, "Name") or label
                names.append(label or device.tag)
            else:
                label = _value(device, "UserName")
                names.append(label or device.tag)
    return names


def _sample(clip) -> str:
    ref = clip.find(".//SampleRef/FileRef")
    if ref is None:
        return ""
    path = _value(ref, "Path")
    if path:
        return path
    relative = ref.find("RelativePath")
    name = _value(ref, "Name")
    if relative is not None:
        if relative.get("Value"):
            return relative.get("Value")
        parts = [element.get("Dir", "") for element in relative.findall("RelativePathElement")]
        return "/".join([p for p in parts if p] + ([name] if name else []))
    return name


def read_als(path: Path) -> Project:
    path = Path(path)
    data = path.read_bytes()
    if data[:2] == b"\x1f\x8b":
        data = bounded_gunzip(data)
    root = xml_root(data, path.name)
    if root.tag != "Ableton":
        raise DawError(f"not an Ableton Live set (root <{root.tag}>)")
    live = root.find("LiveSet")
    if live is None:
        raise DawError("the Ableton file has no LiveSet")
    project = Project("Ableton Live", path.stem, root.get("Creator") or root.get("MinorVersion", ""))
    main = live.find("MainTrack") if live.find("MainTrack") is not None else live.find("MasterTrack")
    if main is not None:
        project.tempo = _float(_value(main, ".//Tempo/Manual"))
        numerator, denominator = _value(main, ".//TimeSignature//Numerator"), _value(main, ".//TimeSignature//Denominator")
        if numerator.isdigit() and denominator.isdigit():
            project.time_signature = (int(numerator), int(denominator))
    beat_seconds = 60.0 / (project.tempo or 120.0)
    end = 0.0
    tracks = live.find("Tracks")
    for element in (list(tracks) if tracks is not None else []):
        kind = TRACK_KINDS.get(element.tag)
        if kind is None:
            continue
        name = _value(element, "Name/UserName") or _value(element, "Name/EffectiveName") or element.tag
        speaker = _value(element, "DeviceChain/Mixer/Speaker/Manual")
        track = DawTrack(name, kind, speaker == "false", _float(_value(element, "DeviceChain/Mixer/Volume/Manual")),
                         _float(_value(element, "DeviceChain/Mixer/Pan/Manual")))
        track.plugins = _devices(element)
        for clip in list(element.iter("AudioClip")) + list(element.iter("MidiClip")):
            start = _float(clip.get("Time") or _value(clip, "CurrentStart"))
            stop = _float(_value(clip, "CurrentEnd"))
            seconds = start * beat_seconds if start is not None else None
            length = (stop - start) * beat_seconds if start is not None and stop is not None else None
            notes = sum(1 for _ in clip.iter("MidiNoteEvent")) if clip.tag == "MidiClip" else 0
            track.clips.append(Clip(_value(clip, "Name"), seconds, length, _sample(clip) if clip.tag == "AudioClip" else "",
                                    notes))
            if seconds is not None and length is not None:
                end = max(end, seconds + length)
        project.tracks.append(track)
    for locator in live.iterfind("Locators/Locators/Locator"):
        time = _float(_value(locator, "Time"))
        project.markers.append((time * beat_seconds if time is not None else None, _value(locator, "Name"), None))
    project.markers.sort(key=lambda m: m[0] or 0)
    project.length = end or None
    collect_media(project, path.parent)
    return project
