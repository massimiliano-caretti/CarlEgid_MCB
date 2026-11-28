"""
Ardour sessions (.ardour): an XML document.

Read: the Session's name, version and sample rate; the tempo map (Ardour 2-6: Tempo beats-per-minute /
note-types-per-minute and Meter divisions-per-bar / note-type; Ardour 7+: Tempos/Tempo npm and Meters/Meter);
Locations (marks, range markers, the session range = the length); Routes (audio / MIDI tracks, busses, the master
bus; mute; gain; the plugins among their Processors: LV2, LADSPA, VST, VST3, AU, Lua); Playlists and their Regions
(position and length: samples in Ardour 2-6, "a<superclock>" or "b<ticks>" in Ardour 7+) joined to their track;
Sources (the audio / MIDI files, looked for in interchange/<session>/audiofiles and midifiles, or at their path).
"""

from __future__ import annotations

from pathlib import Path

from engine.formats.musician_files.daw import Clip, DawTrack, Media, Project, finite_number, resolve_media, xml_root

SUPERCLOCK = 282_240_000                   # Ardour 7+ superclock ticks per second
BEAT_TICKS = 1920
PLUGIN_TYPES = ("ladspa", "lv2", "vst", "windows-vst", "lxvst", "mac-vst", "vst3", "audiounit", "luaproc")


def _position(value: str | None, rate: int, tempo: float | None) -> float | None:
    if not value:
        return None
    try:
        if value[0] == "a":
            return int(value[1:]) / SUPERCLOCK
        if value[0] == "b":
            return int(value[1:]) / BEAT_TICKS * 60.0 / (tempo or 120.0)
        return int(value) / max(1, rate)
    except (ValueError, OverflowError):              # not a number, or too large for a float
        return None


def _float(value: str | None) -> float | None:
    return finite_number(value)


def read_ardour(path: Path) -> Project:
    path = Path(path)
    root = xml_root(path.read_bytes(), path.name)
    if root.tag != "Session":
        from engine.formats.musician_files.daw import DawError
        raise DawError(f"not an Ardour session (root <{root.tag}>)")
    rate = int(_float(root.get("sample-rate")) or 48000)
    project = Project("Ardour", root.get("name") or path.stem, root.get("version", ""), sample_rate=rate)
    tempo = root.find(".//TempoMap//Tempo")
    if tempo is not None:
        project.tempo = _float(tempo.get("npm") or tempo.get("note-types-per-minute") or tempo.get("beats-per-minute"))
    meter = root.find(".//TempoMap//Meter")
    if meter is not None:
        top = _float(meter.get("divisions-per-bar"))
        bottom = _float(meter.get("note-value") or meter.get("note-type"))
        if top and bottom:
            project.time_signature = (int(top), int(bottom))
    for location in root.findall("Locations/Location"):
        flags = location.get("flags", "")
        start = _position(location.get("start"), rate, project.tempo)
        end = _position(location.get("end"), rate, project.tempo)
        if "IsSessionRange" in flags:
            if start is not None and end is not None:
                project.length = end - start
        elif "IsMark" in flags:
            project.markers.append((start, location.get("name", ""), None))
        elif "IsRangeMarker" in flags:
            project.markers.append((start, location.get("name", ""), end))
    project.markers.sort(key=lambda m: m[0] or 0)
    routes: dict[str, DawTrack] = {}
    playlist_owner: dict[str, str] = {}
    for route in root.findall("Routes/Route"):
        flags = route.find("PresentationInfo").get("flags", "") if route.find("PresentationInfo") is not None else route.get("flags", "")
        default = route.get("default-type", "audio")
        if "MasterOut" in flags:
            kind = "master"
        elif "MonitorOut" in flags:
            continue
        elif "Bus" in flags:
            kind = "bus"
        else:
            kind = "midi" if default == "midi" or "MidiTrack" in flags else "audio"
        muted = False
        gain = None
        for control in route.iter("Controllable"):
            if control.get("name") == "mute":
                muted = control.get("value") in ("1", "yes")
            elif control.get("name") in ("gaincontrol", "gain") and gain is None:
                gain = _float(control.get("value"))
        track = DawTrack(route.get("name", "Track"), kind, muted, gain)
        for processor in route.iter("Processor"):
            if processor.get("type") in PLUGIN_TYPES:
                track.plugins.append(processor.get("name", processor.get("type")))
        routes[route.get("id", "")] = track
        for key in ("audio-playlist", "midi-playlist", "playlist"):
            if route.get(key):
                playlist_owner[route.get(key)] = route.get("id", "")
        diskstream = route.find("Diskstream")
        if diskstream is not None and diskstream.get("playlist"):
            playlist_owner[diskstream.get("playlist")] = route.get("id", "")
    sources = {}
    session_dir = path.parent
    interchange = [p for p in (session_dir / "interchange").glob("*/audiofiles")] + \
        [p for p in (session_dir / "interchange").glob("*/midifiles")] if (session_dir / "interchange").is_dir() else []
    for source in root.findall("Sources/Source"):
        name = source.get("name", "")
        sources[source.get("id", "")] = name
        if name and not any(m.path == name for m in project.media):
            media = resolve_media(session_dir, source.get("origin") or name, interchange)
            if media.status == "missing" and source.get("origin"):
                media = resolve_media(session_dir, name, interchange)
            project.media.append(Media(name, media.status, media.resolved))
    by_name = {t.name: t for t in routes.values()}
    for playlist in root.findall("Playlists/Playlist"):
        owner = routes.get(playlist.get("orig-track-id", "")) or routes.get(playlist_owner.get(playlist.get("id", ""), "")) \
            or routes.get(playlist_owner.get(playlist.get("name", ""), "")) or by_name.get(playlist.get("name", "").split(".")[0])
        if owner is None:
            continue
        for region in playlist.findall("Region"):
            start = _position(region.get("position"), rate, project.tempo)
            length = _position(region.get("length"), rate, project.tempo)
            owner.clips.append(Clip(region.get("name", ""), start, length, sources.get(region.get("source-0", ""), "")))
    project.tracks = list(routes.values())
    if project.length is None:
        ends = [c.start + c.length for t in project.tracks for c in t.clips if c.start is not None and c.length is not None]
        project.length = max(ends) if ends else None
    return project
