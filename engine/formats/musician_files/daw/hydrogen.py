"""
Hydrogen drum machine songs (.h2song): XML.

Read: name, author, bpm, the instruments (name, volume, mute, pan, the drumkit they come from, the sample files of
their layers: Hydrogen 0.9 <layer><filename> or 1.x <instrumentComponent><layer><filename>), the patterns (name,
size: 48 ticks per quarter note, number of notes), the pattern sequence (one group per bar: the song length), the
LADSPA effects, the timeline's tags (markers, at a bar) and tempo changes. Samples given by a relative path are
looked for next to the song; those of a named drumkit live in Hydrogen's drumkit folder and are reported as library.

Write: a song from build.py's description: instruments with their sample file, patterns of hits (instrument,
beat, velocity), the pattern sequence.
"""

from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import escape

from engine.formats.musician_files.daw import Clip, DawError, DawTrack, Media, Project, finite_number, resolve_media, xml_root

TICKS_PER_BEAT = 48


def _text(element, path: str, default: str = "") -> str:
    found = element.find(path) if element is not None else None
    return (found.text or "").strip() if found is not None and found.text else default


def _float(text: str) -> float | None:
    return finite_number(text)


def read_h2song(path: Path) -> Project:
    path = Path(path)
    root = xml_root(path.read_bytes(), path.name)
    if root.tag != "song":
        raise DawError(f"not a Hydrogen song (root <{root.tag}>)")
    project = Project("Hydrogen", _text(root, "name") or path.stem, root.get("version") or _text(root, "version"))
    project.tempo = _float(_text(root, "bpm"))
    project.time_signature = (4, 4)
    if _text(root, "author"):
        project.details["author"] = _text(root, "author")[:120]
    instruments: dict[str, DawTrack] = {}
    for instrument in root.findall("instrumentList/instrument"):
        track = DawTrack(_text(instrument, "name") or "Instrument", "drum", _text(instrument, "isMuted") == "true",
                         _float(_text(instrument, "volume")))
        kit = _text(instrument, "drumkit")
        for layer in instrument.iter("layer"):
            filename = _text(layer, "filename")
            if filename:
                track.clips.append(Clip("sample", None, None, filename))
                if not any(m.path == filename for m in project.media):
                    media = resolve_media(path.parent, filename)
                    if media.status == "missing" and kit and not Path(filename).is_absolute():
                        media = Media(filename, "library", f"drumkit {kit}")
                    project.media.append(media)
        if not any(instrument.iter("layer")) and _text(instrument, "filename"):
            filename = _text(instrument, "filename")
            track.clips.append(Clip("sample", None, None, filename))
            project.media.append(resolve_media(path.parent, filename))
        instruments[_text(instrument, "id")] = track
    notes_per_instrument: dict[str, int] = {}
    sizes: dict[str, int] = {}
    for pattern in root.findall("patternList/pattern"):
        name = _text(pattern, "name") or "Pattern"
        project.patterns.append(name)
        size = int(_float(_text(pattern, "size")) or 192)
        sizes[name] = size
        for note in pattern.iter("note"):
            key = _text(note, "instrument")
            notes_per_instrument[key] = notes_per_instrument.get(key, 0) + 1
    for key, count in notes_per_instrument.items():
        track = instruments.get(key)
        if track is not None:
            track.clips.append(Clip("pattern hits", None, None, "", count))
    for fx in root.findall("ladspa/fx"):
        if _text(fx, "name") and _text(fx, "enabled", "true") != "false":
            project.details.setdefault("effects", "")
            project.details["effects"] = (project.details["effects"] + ", " + _text(fx, "name")).strip(", ")
    groups = root.findall("patternSequence/group")
    beat_seconds = 60.0 / (project.tempo or 120.0)
    bar_ticks = []
    for group in groups:
        lengths = [sizes.get((p.text or "").strip(), 192) for p in group.findall("patternID")]
        bar_ticks.append(max(lengths) if lengths else 192)
    if bar_ticks:
        project.length = sum(bar_ticks) / TICKS_PER_BEAT * beat_seconds
    starts = [0]                                       # ticks at the start of each bar (one sum, not one per tag)
    for ticks in bar_ticks:
        starts.append(starts[-1] + ticks)

    def bar_start(bar: int) -> float:
        if not bar_ticks:
            return bar * 4 * beat_seconds
        return starts[max(0, min(bar, len(bar_ticks)))] / TICKS_PER_BEAT * beat_seconds

    for tag in root.iter("newTAG"):
        bar = int(_float(_text(tag, "BAR")) or 0)
        project.markers.append((bar_start(bar), _text(tag, "TAG"), None))
    changes = [(int(_float(_text(b, "BAR")) or 0), _float(_text(b, "BPM"))) for b in root.iter("newBPM")]
    if len(changes) > 1:
        project.details["tempo changes"] = ", ".join(f"bar {bar + 1}: {bpm:g}" for bar, bpm in changes[:10] if bpm)
    project.details["song bars"] = str(len(groups))
    project.tracks = list(instruments.values())
    return project


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def write_h2song(spec: dict) -> str:
    """spec: build.py's drum description (instruments, patterns, sequence)."""
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<song version="1.2.0">', "  <version>1.2.0</version>",
           f"  <bpm>{spec['tempo']:g}</bpm>", "  <volume>0.5</volume>", "  <metronomeVolume>0.5</metronomeVolume>",
           f"  <name>{escape(spec['title'] or 'Untitled Song')}</name>", "  <author>CarlEgid</author>",
           "  <notes></notes>", "  <license></license>", "  <loopEnabled>false</loopEnabled>",
           "  <mode>song</mode>", "  <componentList>", "    <drumkitComponent>", "      <id>0</id>",
           "      <name>Main</name>", "      <volume>1</volume>", "    </drumkitComponent>", "  </componentList>",
           "  <instrumentList>"]
    for number, instrument in enumerate(spec["instruments"]):
        out += ["    <instrument>", f"      <id>{number}</id>", f"      <name>{escape(instrument['name'])}</name>",
                f"      <volume>{instrument['volume']:g}</volume>", f"      <isMuted>{'true' if instrument['mute'] else 'false'}</isMuted>",
                "      <pan_L>1</pan_L>", "      <pan_R>1</pan_R>", "      <gain>1</gain>",
                "      <filterActive>false</filterActive>", "      <Attack>0</Attack>", "      <Decay>0</Decay>",
                "      <Sustain>1</Sustain>", "      <Release>1000</Release>", f"      <midiOutNote>{instrument['midi_note']}</midiOutNote>",
                "      <instrumentComponent>", "        <component_id>0</component_id>", "        <gain>1</gain>",
                "        <layer>", f"          <filename>{escape(instrument['sample'])}</filename>", "          <min>0</min>",
                "          <max>1</max>", "          <gain>1</gain>", "          <pitch>0</pitch>", "        </layer>",
                "      </instrumentComponent>", "    </instrument>"]
    out += ["  </instrumentList>", "  <patternList>"]
    for pattern in spec["patterns"]:
        out += ["    <pattern>", f"      <name>{escape(pattern['name'])}</name>", "      <info></info>",
                "      <category>unknown</category>", f"      <size>{round(pattern['length'] * TICKS_PER_BEAT)}</size>",
                "      <denominator>4</denominator>", "      <noteList>"]
        for hit in pattern["hits"]:
            out += ["        <note>", f"          <position>{round(hit['beat'] * TICKS_PER_BEAT)}</position>",
                    "          <leadlag>0</leadlag>", f"          <velocity>{hit['velocity']:g}</velocity>",
                    "          <pan>0</pan>", "          <pitch>0</pitch>", "          <key>C0</key>", "          <length>-1</length>",
                    f"          <instrument>{hit['instrument']}</instrument>", "          <note_off>false</note_off>",
                    "          <probability>1</probability>", "        </note>"]
        out += ["      </noteList>", "    </pattern>"]
    out += ["  </patternList>", "  <virtualPatternList></virtualPatternList>", "  <patternSequence>"]
    for name in spec["sequence"]:
        out += ["    <group>", f"      <patternID>{escape(name)}</patternID>", "    </group>"]
    out += ["  </patternSequence>", "  <ladspa></ladspa>", "  <timeline>"]
    for bar, label in spec["tags"]:
        out += ["    <timeLineTag>", "      <newTAG>", f"        <BAR>{bar}</BAR>", f"        <TAG>{escape(label)}</TAG>",
                "      </newTAG>", "    </timeLineTag>"]
    out += ["  </timeline>", "</song>"]
    return "\n".join(out) + "\n"
