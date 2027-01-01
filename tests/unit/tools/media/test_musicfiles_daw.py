"""
I50 DAW projects (engine/formats/musician_files/daw; create_daw_project in engine/tools/media/musician_files.py):

  - Reaper .rpp, Ardour .ardour (Ardour 6 samples and Ardour 7 superclock positions), Audacity .aup3 (SQLite with
    the binary XML document, built here), LMMS .mmp / .mmpz, Hydrogen .h2song, Ableton .als (gzip): tracks, tempo,
    time signature, markers / regions, plugins, clips, notes, media found / missing / library / inside;
  - hostile input: entity declarations refused, a compression bomb capped, a non-Audacity SQLite file refused;
  - create_daw_project: Reaper / LMMS / Hydrogen written from JSON, read back and checked; readable errors; never
    overwritten;
  - inspect_file / summarize_document (an .aup3 is not described as a plain SQLite database), the upload
    description, the knowledge extractor.
"""

from __future__ import annotations

import asyncio
import gzip
import sqlite3
import struct
import zlib
from pathlib import Path

import pytest

from engine.formats.musician_files.daw import DawError, read_project

RPP = """<REAPER_PROJECT 0.1 "6.80/linux-x86_64" 1690000000
  RIPPLE 0
  TEMPO 96 3 4
  SAMPLERATE 48000 0 0
  MARKER 1 0 "Intro" 0
  MARKER 2 10.5 "Chorus" 1
  MARKER 2 20 "" 1
  <TRACK {AAAA}
    NAME "Guitar DI"
    VOLPAN 0.5 -0.25 -1 -1 1
    MUTESOLO 1 0 0
    <FXCHAIN
      SHOW 0
      <VST "VST: ReaComp (Cockos)" reacomp.vst.so 0 "" 1919247213<5653547265636D72656163>
        bWNlcgAAAAAAAAAAAAAAAA==
      >
      <JS loser/3BandEQ ""
        0 200 0 2000 0 0
      >
    >
    <ITEM
      POSITION 2
      LENGTH 8.5
      NAME "take 1"
      <SOURCE WAVE
        FILE "audio/gtr.wav"
      >
    >
    <ITEM
      POSITION 12
      LENGTH 4
      <SOURCE WAVE
        FILE "/nowhere/lost take.wav"
      >
    >
  >
  <TRACK
    NAME Keys
    <ITEM
      POSITION 0
      LENGTH 4
      <SOURCE MIDI
        HASDATA 1 960 QN
        E 0 90 3c 60
        E 480 80 3c 00
        E 0 90 40 50
        E 480 80 40 00
      >
    >
  >
>
"""

ARDOUR6 = """<?xml version="1.0" encoding="UTF-8"?>
<Session version="6000" name="demo" sample-rate="48000">
  <Sources>
    <Source name="Vocals-1.wav" type="audio" id="10"/>
    <Source name="Lost.wav" type="audio" id="11"/>
  </Sources>
  <Locations>
    <Location id="1" name="session" start="0" end="960000" flags="IsSessionRange"/>
    <Location id="2" name="Verse" start="48000" end="48000" flags="IsMark"/>
    <Location id="3" name="Solo" start="96000" end="192000" flags="IsRangeMarker"/>
  </Locations>
  <Routes>
    <Route id="100" name="Master" default-type="audio"><PresentationInfo flags="MasterOut"/></Route>
    <Route id="200" name="Vocals" default-type="audio" audio-playlist="300"><PresentationInfo flags="AudioTrack,OrderSet"/>
      <Controllable name="mute" value="1"/>
      <Processor type="lv2" name="ACE Compressor"/><Processor type="meter" name="meter"/></Route>
  </Routes>
  <Playlists>
    <Playlist id="300" name="Vocals" orig-track-id="200">
      <Region name="Vocals-1" position="48000" length="96000" source-0="10"/>
      <Region name="Lost" position="200000" length="48000" source-0="11"/>
    </Playlist>
  </Playlists>
  <TempoMap><Tempo beats-per-minute="128" note-type="4"/><Meter divisions-per-bar="4" note-type="4"/></TempoMap>
</Session>
"""

ARDOUR7 = """<?xml version="1.0" encoding="UTF-8"?>
<Session version="7003" name="seven" sample-rate="44100">
  <Locations><Location id="2" name="Drop" start="a564480000" end="a564480000" flags="IsMark"/></Locations>
  <Routes><Route id="5" name="Synth" default-type="midi"><PresentationInfo flags="MidiTrack"/></Route></Routes>
  <TempoMap><Tempos><Tempo npm="140" note-type="4"/></Tempos><Meters><Meter note-value="8" divisions-per-bar="6"/></Meters></TempoMap>
</Session>
"""

LMMS = """<?xml version="1.0"?>
<!DOCTYPE lmms-project>
<lmms-project version="1.0" creator="LMMS" creatorversion="1.2.2" type="song">
  <head bpm="140" timesig_numerator="4" timesig_denominator="4" mastervol="100"/>
  <song>
    <trackcontainer type="song">
      <track type="0" name="Lead" muted="0">
        <instrumenttrack vol="80" pan="-20">
          <instrument name="tripleoscillator"><tripleoscillator/></instrument>
          <fxchain enabled="1" numofeffects="1">
            <effect name="ladspaeffect"><key><attribute name="file" value="caps"/><attribute name="plugin" value="Plate"/></key></effect>
          </fxchain>
        </instrumenttrack>
        <pattern pos="0" len="192" name="riff" steps="16">
          <note pos="0" len="48" key="57" vol="100"/><note pos="48" len="48" key="60" vol="100"/>
        </pattern>
      </track>
      <track type="0" name="Kick" muted="1">
        <instrumenttrack vol="100" pan="0"><instrument name="audiofileprocessor"><audiofileprocessor src="drums/kick01.ogg"/></instrument></instrumenttrack>
      </track>
      <track type="2" name="Loop" muted="0">
        <sampletrack vol="100"/>
        <sampletco pos="192" len="384" src="samples/loop.wav"/>
      </track>
    </trackcontainer>
  </song>
</lmms-project>
"""

H2SONG = """<?xml version="1.0" encoding="UTF-8"?>
<song version="1.1.1">
  <bpm>100</bpm><name>Groove</name><author>Me</author>
  <instrumentList>
    <instrument><id>0</id><name>Kick</name><volume>1</volume><isMuted>false</isMuted><drumkit>GMRockKit</drumkit>
      <instrumentComponent><component_id>0</component_id><layer><filename>Kick-Soft.wav</filename></layer></instrumentComponent></instrument>
    <instrument><id>1</id><name>Snare</name><volume>0.8</volume><isMuted>true</isMuted>
      <layer><filename>/nowhere/snare.flac</filename></layer></instrument>
  </instrumentList>
  <patternList>
    <pattern><name>A</name><size>192</size><noteList>
      <note><position>0</position><instrument>0</instrument></note><note><position>96</position><instrument>0</instrument></note>
      <note><position>48</position><instrument>1</instrument></note></noteList></pattern>
    <pattern><name>B</name><size>96</size><noteList/></pattern>
  </patternList>
  <patternSequence><group><patternID>A</patternID></group><group><patternID>B</patternID></group></patternSequence>
  <ladspa><fx><name>TAP Reverb</name><enabled>true</enabled></fx></ladspa>
  <timeline><timeLineTag><newTAG><BAR>1</BAR><TAG>Break</TAG></newTAG></timeLineTag></timeline>
</song>
"""

ALS = """<?xml version="1.0" encoding="UTF-8"?>
<Ableton MajorVersion="5" MinorVersion="11.0_433" Creator="Ableton Live 11.0">
  <LiveSet>
    <Tracks>
      <AudioTrack Id="1"><Name><EffectiveName Value="1-Audio"/><UserName Value="Drums"/></Name>
        <DeviceChain><Mixer><Speaker><Manual Value="false"/></Speaker><Volume><Manual Value="0.5"/></Volume></Mixer>
          <DeviceChain><Devices><Compressor2 Id="0"/><PluginDevice Id="1"><PluginDesc><VstPluginInfo><PlugName Value="Valhalla"/></VstPluginInfo></PluginDesc></PluginDevice></Devices></DeviceChain>
          <MainSequencer><Sample><ArrangerAutomation><Events>
            <AudioClip Time="8"><CurrentStart Value="8"/><CurrentEnd Value="16"/><Name Value="beat"/>
              <SampleRef><FileRef><RelativePath Value="Samples/Imported/beat.wav"/><Path Value=""/></FileRef></SampleRef></AudioClip>
          </Events></ArrangerAutomation></Sample></MainSequencer></DeviceChain></AudioTrack>
      <MidiTrack Id="2"><Name><EffectiveName Value="2-MIDI"/><UserName Value=""/></Name>
        <DeviceChain><DeviceChain><Devices><OriginalSimpler Id="0"/></Devices></DeviceChain>
          <MainSequencer><ClipSlotList><ClipSlot><ClipSlot><Value><MidiClip Time="0"><CurrentStart Value="0"/><CurrentEnd Value="4"/>
            <Notes><KeyTracks><KeyTrack><Notes><MidiNoteEvent Time="0"/><MidiNoteEvent Time="1"/></Notes></KeyTrack></KeyTracks></Notes>
          </MidiClip></Value></ClipSlot></ClipSlot></ClipSlotList></MainSequencer></DeviceChain></MidiTrack>
    </Tracks>
    <MainTrack><DeviceChain><Mixer><Tempo><Manual Value="120"/></Tempo></Mixer></DeviceChain></MainTrack>
    <Locators><Locators><Locator Id="0"><Time Value="16"/><Name Value="Drop"/></Locator></Locators></Locators>
  </LiveSet>
</Ableton>
"""


# --------------------------------------------------------------------------- #
# Audacity: the binary XML encoder used to build a project
# --------------------------------------------------------------------------- #

class Encoder:
    def __init__(self):
        self.names: dict[str, int] = {}
        self.dict = bytearray(b"\x00\x04")                  # char size 4 (UTF-32 as on Linux)
        self.doc = bytearray()

    def name(self, text: str) -> int:
        if text not in self.names:
            self.names[text] = len(self.names)
            raw = text.encode("utf-32-le")
            self.dict += b"\x0f" + struct.pack("<HH", self.names[text], len(raw)) + raw
        return self.names[text]

    def start(self, tag: str, **attrs):
        self.doc += b"\x01" + struct.pack("<H", self.name(tag))
        for key, value in attrs.items():
            if isinstance(value, bool):
                self.doc += b"\x05" + struct.pack("<HB", self.name(key), value)
            elif isinstance(value, int):
                self.doc += (b"\x07" + struct.pack("<Hq", self.name(key), value)) if value > 2**31 else \
                    (b"\x04" + struct.pack("<Hi", self.name(key), value))
            elif isinstance(value, float):
                self.doc += b"\x0a" + struct.pack("<Hdi", self.name(key), value, 6)
            else:
                raw = str(value).encode("utf-32-le")
                self.doc += b"\x03" + struct.pack("<Hi", self.name(key), len(raw)) + raw
        return self

    def end(self, tag: str):
        self.doc += b"\x02" + struct.pack("<H", self.name(tag))
        return self


def make_aup3(path: Path, missing_block: bool = False) -> Path:
    encoder = Encoder()
    encoder.start("project", rate=44100.0, audacityversion="3.4.2", time_signature_tempo=90.0,
                  time_signature_upper=3, time_signature_lower=4)
    encoder.start("tags").start("tag", name="TITLE", value="Podcast").end("tag").end("tags")
    encoder.start("wavetrack", name="Voice", mute=False, gain=0.5, pan=0.0, rate=44100)
    encoder.start("waveclip", offset=1.5, name="intro")
    encoder.start("sequence", numsamples=88200).start("waveblock", start=0, blockid=1).end("waveblock")
    encoder.start("waveblock", start=44100, blockid=2).end("waveblock").end("sequence")
    encoder.start("effects").start("effect", id="Echo").end("effect").end("effects")
    encoder.end("waveclip").end("wavetrack")
    encoder.start("labeltrack", name="Labels").start("label", t=0.5, t1=0.5, title="Start").end("label")
    encoder.start("label", t=2.0, t1=3.0, title="Ad").end("label").end("labeltrack")
    encoder.end("project")
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE project (id INTEGER PRIMARY KEY, dict BLOB, doc BLOB)")
    connection.execute("CREATE TABLE autosave (id INTEGER PRIMARY KEY, dict BLOB, doc BLOB)")
    connection.execute("CREATE TABLE sampleblocks (blockid INTEGER PRIMARY KEY, sampleformat INTEGER, samples BLOB)")
    connection.execute("INSERT INTO project VALUES (1, ?, ?)", (bytes(encoder.dict), bytes(encoder.doc)))
    for block in ([1] if missing_block else [1, 2]):
        connection.execute("INSERT INTO sampleblocks VALUES (?, 0, ?)", (block, b"\0" * 16))
    connection.commit()
    connection.close()
    return path


# --------------------------------------------------------------------------- #
# Readers
# --------------------------------------------------------------------------- #

def test_reaper(tmp_path):
    (tmp_path / "audio").mkdir()
    (tmp_path / "audio" / "gtr.wav").write_bytes(b"RIFF")
    path = tmp_path / "song.rpp"
    path.write_text(RPP)
    project = read_project(path)
    assert project.format == "Reaper" and project.tempo == 96 and project.time_signature == (3, 4)
    assert project.sample_rate == 48000 and project.markers == [(0.0, "Intro", None), (10.5, "Chorus", 20.0)]
    guitar, keys = project.tracks
    assert guitar.name == "Guitar DI" and guitar.muted and guitar.volume == 0.5 and guitar.pan == -0.25
    assert guitar.plugins == ["VST: ReaComp (Cockos)", "loser/3BandEQ"]
    assert [c.media for c in guitar.clips] == ["audio/gtr.wav", "/nowhere/lost take.wav"]
    assert keys.kind == "midi" and keys.notes == 2 and project.length == 16
    assert {m.path: m.status for m in project.media} == {"audio/gtr.wav": "found", "/nowhere/lost take.wav": "missing"}


def test_ardour_6_and_7(tmp_path):
    session = tmp_path / "demo"
    (session / "interchange" / "demo" / "audiofiles").mkdir(parents=True)
    (session / "interchange" / "demo" / "audiofiles" / "Vocals-1.wav").write_bytes(b"RIFF")
    path = session / "demo.ardour"
    path.write_text(ARDOUR6)
    project = read_project(path)
    assert project.tempo == 128 and project.time_signature == (4, 4) and project.length == 20.0
    assert project.markers == [(1.0, "Verse", None), (2.0, "Solo", 4.0)]
    master, vocals = project.tracks
    assert master.kind == "master" and vocals.muted and vocals.plugins == ["ACE Compressor"]
    assert [(c.start, c.length, c.media) for c in vocals.clips][0] == (1.0, 2.0, "Vocals-1.wav")
    assert {m.path: m.status for m in project.media} == {"Vocals-1.wav": "found", "Lost.wav": "missing"}
    seven = tmp_path / "seven.ardour"
    seven.write_text(ARDOUR7)
    project = read_project(seven)
    assert project.tempo == 140 and project.time_signature == (6, 8) and project.markers == [(2.0, "Drop", None)]
    assert project.tracks[0].kind == "midi"


def test_audacity(tmp_path):
    project = read_project(make_aup3(tmp_path / "talk.aup3"))
    assert project.format == "Audacity" and project.version == "3.4.2" and project.sample_rate == 44100
    assert project.tempo == 90 and project.time_signature == (3, 4) and project.details["title"] == "Podcast"
    voice, labels = project.tracks
    assert voice.name == "Voice" and voice.volume == 0.5 and voice.plugins == ["Echo"]
    assert voice.clips[0].start == 1.5 and voice.clips[0].length == 2.0 and project.length == 3.5
    assert labels.kind == "labels" and project.markers == [(0.5, "Start", None), (2.0, "Ad", 3.0)]
    assert [(m.path, m.status) for m in project.media] == [("2 audio blocks stored in the project", "inside")]
    damaged = read_project(make_aup3(tmp_path / "damaged.aup3", missing_block=True))
    assert damaged.media[0].status == "missing" and any("missing" in w for w in damaged.warnings)
    other = tmp_path / "other.aup3"
    sqlite3.connect(other).execute("CREATE TABLE t (x)").connection.commit()
    with pytest.raises(DawError, match="no 'project' table"):
        read_project(other)


def test_lmms_mmp_and_mmpz(tmp_path):
    (tmp_path / "samples").mkdir()
    path = tmp_path / "beat.mmp"
    path.write_text(LMMS)
    compressed = tmp_path / "beat.mmpz"
    compressed.write_bytes(struct.pack(">I", len(LMMS.encode())) + zlib.compress(LMMS.encode()))
    for file in (path, compressed):
        project = read_project(file)
        assert project.tempo == 140 and project.time_signature == (4, 4) and project.version == "1.2.2"
        lead, kick, loop = project.tracks
        assert lead.kind == "instrument" and lead.instrument == "tripleoscillator" and lead.notes == 2
        assert lead.volume == 0.8 and lead.pan == -0.2 and lead.plugins == ["ladspaeffect: Plate"]
        assert kick.muted and kick.instrument == "audiofileprocessor"
        assert loop.kind == "sample" and loop.clips[0].start == pytest.approx(60 / 140 * 4)
        assert {m.path: m.status for m in project.media} == {"drums/kick01.ogg": "library", "samples/loop.wav": "missing"}
    bomb = tmp_path / "bomb.mmpz"
    bomb.write_bytes(struct.pack(">I", 2**31) + zlib.compress(b"<" * 1000))
    with pytest.raises(DawError, match="expands"):
        read_project(bomb)


def test_hydrogen_and_ableton(tmp_path):
    path = tmp_path / "groove.h2song"
    path.write_text(H2SONG)
    project = read_project(path)
    assert project.title == "Groove" and project.tempo == 100 and project.details["author"] == "Me"
    kick, snare = project.tracks
    assert kick.notes == 2 and snare.notes == 1 and snare.muted and kick.kind == "drum"
    assert project.patterns == ["A", "B"] and project.details["song bars"] == "2"
    assert project.length == pytest.approx(0.6 * 6) and project.markers == [(pytest.approx(2.4), "Break", None)]
    assert {m.path: m.status for m in project.media} == {"Kick-Soft.wav": "library", "/nowhere/snare.flac": "missing"}
    assert project.details["effects"] == "TAP Reverb"
    als = tmp_path / "set.als"
    als.write_bytes(gzip.compress(ALS.encode()))
    project = read_project(als)
    assert project.format == "Ableton Live" and project.version == "Ableton Live 11.0" and project.tempo == 120
    drums, midi = project.tracks
    assert drums.name == "Drums" and drums.muted and drums.plugins == ["Compressor2", "Valhalla"]
    assert drums.clips[0].start == 4.0 and drums.clips[0].length == 4.0 and drums.clips[0].media == "Samples/Imported/beat.wav"
    assert midi.name == "2-MIDI" and midi.notes == 2 and midi.plugins == ["OriginalSimpler"]
    assert project.markers == [(8.0, "Drop", None)] and project.media[0].status == "missing"


def test_hostile_xml_is_refused(tmp_path):
    path = tmp_path / "evil.h2song"
    path.write_text('<?xml version="1.0"?><!DOCTYPE song [<!ENTITY a "aaaa">]><song><name>&a;</name></song>')
    with pytest.raises(Exception, match="entity"):
        read_project(path)
    with pytest.raises(DawError, match="not a Reaper project"):
        bad = tmp_path / "bad.rpp"
        bad.write_text("<OTHER\n>\n")
        read_project(bad)


# --------------------------------------------------------------------------- #
# create_daw_project
# --------------------------------------------------------------------------- #

PROJECT = {"title": "Demo", "tempo": 100, "time_signature": "4/4",
           "markers": [{"name": "Verse", "beat": 4}, {"name": "Chorus", "beat": 8, "end_beat": 16}],
           "tracks": [{"name": "Guitar", "volume_db": -6, "pan": -0.5, "clips": [{"file": "audio/gtr.wav", "start": 0, "length": 8}]},
                      {"name": "Piano", "notes": [{"pitch": "C4", "start": 0, "duration": 1}, {"pitch": 64, "start": 1, "duration": 1},
                                                  {"pitch": "G4", "start": 2, "duration": 2, "velocity": 90}]}]}
DRUMS = {"title": "Beat", "tempo": 92, "markers": [{"name": "Fill", "beat": 8}],
         "instruments": [{"name": "Kick", "sample": "kick.wav"}, {"name": "Snare", "sample": "snare.wav", "drum": "snare"}],
         "patterns": [{"name": "Main", "length": 4, "hits": [{"instrument": "Kick", "beat": 0}, {"instrument": 1, "beat": 1, "velocity": 100},
                                                              {"instrument": "Kick", "beat": 2.5}]}],
         "sequence": ["Main", "Main", "Main"]}


def make_context(services, conversation_id="daw"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def run_tool(services, arguments):
    from engine.tools.media.musician_files import CreateDawProjectTool

    context = make_context(services)
    return asyncio.run(CreateDawProjectTool().run(arguments, context)), context


@pytest.mark.parametrize("fmt, project, suffix", [("reaper", PROJECT, ".rpp"), ("lmms", PROJECT, ".mmp"),
                                                  ("hydrogen", DRUMS, ".h2song")])
def test_create_daw_project_writes_and_checks(services, fmt, project, suffix):
    result, context = run_tool(services, {"format": fmt, "project": project})
    assert result.ok, result.output
    assert "Read back and checked" in result.output
    target = Path(result.files[0])
    assert target.suffix == suffix and target.parent == context.workspace / "outputs"
    written = read_project(target)
    if fmt == "hydrogen":
        assert written.tempo == 92 and [t.name for t in written.tracks] == ["Kick", "Snare"]
        assert sum(t.notes for t in written.tracks) == 3 and written.markers[0][1] == "Fill"
        assert written.details["song bars"] == "3"
    else:
        assert written.tempo == 100 and sum(t.notes for t in written.tracks) == 3
        guitar = written.tracks[0]
        assert guitar.volume == pytest.approx(10 ** (-6 / 20), abs=0.01) and guitar.pan == pytest.approx(-0.5)
    if fmt == "reaper":
        assert written.markers == [(pytest.approx(2.4), "Verse", None), (pytest.approx(4.8), "Chorus", pytest.approx(9.6))]
        assert written.tracks[0].clips[0].length == pytest.approx(4.8)
    if fmt == "lmms":
        assert "LMMS projects have no markers" in result.output
    again, _ = run_tool(services, {"format": fmt, "project": project})
    assert Path(again.files[0]).name == target.stem + "_2" + suffix


@pytest.mark.parametrize("arguments, expected", [
    ({"format": "ardour", "project": PROJECT}, "cannot be written"),
    ({"format": "reaper", "project": {"tracks": []}}, "at least one track"),
    ({"format": "reaper", "project": {"tempo": 5, "tracks": [{}]}}, "tempo must be between"),
    ({"format": "lmms", "project": {"tracks": [{"notes": [{"pitch": "H9"}]}]}}, "track 1 note 1"),
    ({"format": "hydrogen", "project": {"instruments": [{"name": "K", "sample": "k.wav"}], "patterns": [
        {"hits": [{"instrument": "Tom"}]}]}}, "no instrument called 'Tom'"),
    ({"format": "reaper", "project": "not json"}, "must be a JSON object"),
])
def test_errors_are_readable(services, arguments, expected):
    result, _ = run_tool(services, arguments)
    assert not result.ok and expected in result.output, result.output


# --------------------------------------------------------------------------- #
# Reading through the tools, uploads, knowledge
# --------------------------------------------------------------------------- #

def test_inspect_summarize_upload_and_knowledge(services, tmp_path):
    from engine.api.routes.files.files import describe_musicfile_upload, describe_sqlite_upload
    from engine.knowledge.loaders.documents import extractor_for, load_document_full
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    rpp = tmp_path / "song.rpp"
    rpp.write_text(RPP)
    (tmp_path / "audio").mkdir()
    (tmp_path / "audio" / "gtr.wav").write_bytes(b"RIFF")
    aup3 = make_aup3(tmp_path / "talk.aup3")
    context = make_context(services)
    for tool in (InspectFileTool(), SummarizeDocumentTool()):
        result = asyncio.run(tool.run({"path": str(rpp)}, context))
        assert result.ok and "Reaper project song.rpp" in result.output and "Markers (2)" in result.output
        assert "Media files (2, 1 missing)" in result.output and "create_daw_project" in result.output
        audacity = asyncio.run(tool.run({"path": str(aup3)}, context))
        assert audacity.ok and audacity.output.startswith("Audacity project talk.aup3"), audacity.output
    info = services.files.save_bytes("upload-daw", "talk.aup3", aup3.read_bytes())
    described = asyncio.run(describe_musicfile_upload(services, asyncio.run(describe_sqlite_upload(services, info))))
    assert described["description"].startswith('Audacity project, "talk", 2 tracks, 90 bpm, 0:03.5, 2 markers')
    assert extractor_for(rpp).name == "daw"
    document = load_document_full(rpp)
    assert "Guitar DI" in document.sections[0].text
