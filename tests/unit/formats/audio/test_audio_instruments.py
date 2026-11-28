"""
I51 instruments: SoundFont .sf2 / .sf3 and SFZ (engine/formats/audio/soundfont.py, sfz.py, audition.py,
engine/tools/media/instruments.py):

  - a SoundFont read: info, presets (bank:program, drums), instruments with their zones, samples (rate, root, loop,
    type); presets found by number / name; an SF3 compressed sample said; damaged files refused;
  - an SFZ read: #define, default_path, <group> inheritance, #include inside the folder (outside refused), note
    names, missing samples;
  - audition: CarlEgid's sample player for a SoundFont (the pitch of the WAV follows the note) and for an SFZ; the
    real FluidSynth when it is installed (skipped otherwise); SF3 without FluidSynth gives a clear message;
  - inspect_file / summarize_document / uploads describe them; the tool is keyword-only (unrelated prompts
    byte-identical), registered with the document policy.
"""

from __future__ import annotations

import asyncio
import json
import wave
from pathlib import Path

import numpy as np
import pytest

from engine.formats.audio import AudioError, audio_family, is_instrument_file
from tests.support.samples import audio_samples as samples


def make_context(services, conversation_id="instruments"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def run_tool(services, arguments, context=None):
    from engine.tools.media.instruments import InstrumentTool

    context = context or make_context(services)
    return asyncio.run(InstrumentTool().run(arguments, context)), context


def dominant_hz(path: Path, start_s: float, length_s: float) -> float:
    with wave.open(str(path)) as handle:
        rate = handle.getframerate()
        channels = handle.getnchannels()                    # FluidSynth writes stereo
        data = np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2").astype(np.float32)
        data = data.reshape(-1, channels).mean(axis=1)
    piece = data[int(start_s * rate):int((start_s + length_s) * rate)]
    spectrum = np.abs(np.fft.rfft(piece * np.hanning(piece.size)))
    return float(np.argmax(spectrum[1:]) + 1) * rate / piece.size


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def test_soundfont_read(tmp_path):
    from engine.formats.audio.soundfont import find_preset, preset_samples, read_soundfont

    path = samples.soundfont_file(tmp_path / "test.sf2")
    assert is_instrument_file(path) and audio_family(path) == "instrument"
    font = read_soundfont(path)
    assert (font.version, font.info["name"], font.info["author"]) == ("2.04", "Test Font", "Tester")
    assert [(p.bank, p.program, p.name) for p in font.presets] == [(0, 0, "Sine Lead"), (128, 0, "Kit")]
    assert [i.name for i in font.instruments] == ["Sine Inst"]
    sample = font.samples[0]
    assert (sample.name, sample.rate, sample.pitch, sample.frames, sample.compressed) == ("sine A4", 22050, 69, 2205,
                                                                                         False)
    zone = font.instruments[0].zones[0]
    assert zone.target == 0 and zone.loop_mode == 1 and zone.key_range == (0, 127)
    assert find_preset(font, "kit").bank == 128 and find_preset(font, 0, 0).name == "Sine Lead"
    assert find_preset(font, None).name == "Sine Lead"
    assert len(preset_samples(font, font.presets[0])) == 1
    with pytest.raises(AudioError, match="no preset"):
        find_preset(font, "violin")
    compressed = read_soundfont(samples.soundfont_file(tmp_path / "test.sf3", compressed=True))
    assert compressed.compressed and "Ogg Vorbis" in compressed.notes[0]


def test_damaged_soundfont_is_refused(tmp_path):
    from engine.formats.audio.soundfont import read_soundfont

    data = samples.soundfont_file(tmp_path / "ok.sf2").read_bytes()
    broken = tmp_path / "broken.sf2"
    broken.write_bytes(data[:len(data) - 200])
    with pytest.raises(AudioError):
        read_soundfont(broken)
    fake = tmp_path / "fake.sf2"
    fake.write_bytes(b"RIFF\0\0\0\0WAVE")
    assert not is_instrument_file(fake)


def test_sfz_read(tmp_path):
    from engine.formats.audio.sfz import note_number, read_sfz

    assert (note_number("c4"), note_number("C#4"), note_number("db4"), note_number("a-1"), note_number("72")) == (
        60, 61, 61, 9, 72)
    sfz = samples.sfz_folder(tmp_path / "piano")
    (tmp_path / "outside.sfz").write_text("<region> sample=evil.wav\n")
    instrument = read_sfz(sfz)
    low, high, extra = instrument.regions
    assert (low.sample, low.low, low.high, low.root) == ("samples/low.wav", 48, 59, 45)
    assert (high.low, high.high, high.root, high.high_velocity) == (60, 84, 69, 100)
    assert high.opcodes["ampeg_release"] == "0.3" and high.opcodes["loop_mode"] == "loop_continuous"
    assert extra.sample == "samples/missing.wav" and extra.low == extra.high == 90
    assert instrument.includes == ["extra.sfz"]
    assert any("../outside.sfz" in note for note in instrument.notes)
    from engine.tools.media.instruments import describe_sfz

    text = describe_sfz(instrument)
    assert "3 regions in 1 groups, 3 samples (1 missing)" in text and "Missing samples: samples/missing.wav" in text
    empty = tmp_path / "empty.sfz"
    empty.write_text("<control> default_path=x/\n")
    with pytest.raises(AudioError, match="no <region>"):
        read_sfz(empty)


# --------------------------------------------------------------------------- #
# Audition
# --------------------------------------------------------------------------- #

def test_builtin_audition_of_a_soundfont(services, tmp_path):
    path = samples.soundfont_file(tmp_path / "test.sf2")
    result, context = run_tool(services, {"action": "audition", "path": str(path), "preset": "0", "notes": ["A4", "A5"],
                                          "seconds": 3, "engine": "builtin"})
    assert result.ok, result.output
    target = context.workspace / "outputs" / "test_Sine_Lead_audition.wav"
    assert result.files == [target] and "CarlEgid's simple sample player" in result.output
    assert dominant_hz(target, 0.1, 0.4) == pytest.approx(440, rel=0.03)            # the sample's own pitch
    assert dominant_hz(target, 0.9, 0.4) == pytest.approx(880, rel=0.03)            # an octave up
    sf3 = samples.soundfont_file(tmp_path / "test.sf3", compressed=True)
    refused, _ = run_tool(services, {"action": "audition", "path": str(sf3), "engine": "builtin"}, context)
    assert not refused.ok and "FluidSynth is needed" in refused.output


def test_sfz_audition(services, tmp_path):
    sfz = samples.sfz_folder(tmp_path / "piano")
    result, context = run_tool(services, {"action": "audition", "path": str(sfz), "notes": ["A4"], "seconds": 2})
    assert result.ok, result.output
    assert "FluidSynth does not read SFZ" in result.output
    assert dominant_hz(result.files[0], 0.1, 0.3) == pytest.approx(880, rel=0.03)
    missing, _ = run_tool(services, {"action": "audition", "path": str(sfz), "notes": [90]}, context)
    assert not missing.ok and "missing samples: samples/missing.wav" in missing.output
    refused, _ = run_tool(services, {"action": "audition", "path": str(sfz), "engine": "fluidsynth"}, context)
    assert not refused.ok and "does not read SFZ" in refused.output


def _installed_fluidsynth() -> str | None:
    from engine.core.platform.program_paths import conda_env_prefix, which

    found = which("fluidsynth")
    if found:
        return found
    prefix = conda_env_prefix("carlegid_tools")
    candidate = prefix / "bin" / "fluidsynth" if prefix else None
    return str(candidate) if candidate and candidate.is_file() else None


@pytest.mark.skipif(_installed_fluidsynth() is None, reason="FluidSynth not installed")
def test_fluidsynth_audition_when_installed(services, tmp_path):
    services.settings.midi.fluidsynth = _installed_fluidsynth()
    path = samples.soundfont_file(tmp_path / "test.sf2")
    result, context = run_tool(services, {"action": "audition", "path": str(path), "notes": ["A4"], "seconds": 2})
    assert result.ok, result.output
    assert "Played by FluidSynth" in result.output
    assert dominant_hz(result.files[0], 0.1, 0.3) == pytest.approx(440, rel=0.03)
    assert not list((context.workspace / "outputs").glob("*.mid"))             # the temporary MIDI file is gone
    drums, _ = run_tool(services, {"action": "audition", "path": str(path), "preset": "Kit"}, context)
    assert drums.ok and "preset 128:0 \"Kit\", notes C2 D2 F#2 A#2 C#3" in drums.output


def test_midi_bytes_select_bank_and_program():
    from engine.formats.audio.audition import midi_bytes, timeline
    from engine.formats.midi.smf import read_midi_bytes

    midi = read_midi_bytes(midi_bytes(timeline([60, 64], 2.0), program=5, bank=1))
    messages = [(e.type, list(e.data)) for t in midi.tracks for e in t.events if e.type not in ("meta", "sysex")]
    assert ("control_change", [0, 1]) in messages and ("program_change", [5]) in messages
    assert sum(1 for kind, _ in messages if kind == "note_on") == 4               # two notes, then the chord


# --------------------------------------------------------------------------- #
# Wiring
# --------------------------------------------------------------------------- #

def test_info_inspect_and_uploads(services, tmp_path):
    from engine.api.routes.files.files import describe_audio_upload
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    path = samples.soundfont_file(tmp_path / "test.sf2")
    sfz = samples.sfz_folder(tmp_path / "piano")
    info, context = run_tool(services, {"action": "info", "path": str(path)})
    assert info.ok and "128:0   Kit - Sine Inst" in info.output and "sine A4: 22050 Hz" in info.output
    for tool in (InspectFileTool(), SummarizeDocumentTool()):
        assert "SoundFont test.sf2: \"Test Font\"" in asyncio.run(tool.run({"path": str(path)}, context)).output
        assert "SFZ instrument piano.sfz" in asyncio.run(tool.run({"path": str(sfz)}, context)).output
    upload = services.files.save_bytes("up", "font.sf2", path.read_bytes())
    described = asyncio.run(describe_audio_upload(services, upload))
    assert described["description"] == "SoundFont 2.04, 2 presets, 1 samples: \"Test Font\""
    bad, _ = run_tool(services, {"action": "info", "path": str(tmp_path / "piano" / "samples" / "low.wav")}, context)
    assert not bad.ok and "not a SoundFont" in bad.output


class SameVector:
    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def selected(registry, text, conversation_id=None):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    selector = ToolSelector(registry, SameVector(), "embed-model")
    return asyncio.run(selector.select(text, computer_access=True, conversation_id=conversation_id))


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "summarize this pdf report",
                                  "fix the failing test in parser.py", "play some music"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.tools.framework.registry import ToolRegistry, default_tools

    with_tool = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name != "instrument"]), text, "c1")
    assert "instrument" not in [t.name for t in with_tool]
    assert json.dumps([t.schema() for t in with_tool]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["what presets are in this soundfont?", "fammi sentire piano.sfz",
                                  "audition the .sf2 file", "render it with fluidsynth"])
def test_instrument_requests_get_the_tool(text):
    from engine.tools.framework.registry import ToolRegistry

    assert "instrument" in [t.name for t in selected(ToolRegistry(), text)]


def test_registered_with_the_document_policy(services):
    from engine.core.settings import AudioSettings

    tool = services.tools.get("instrument")
    assert tool is not None and tool.group == "documents"
    assert services.permissions.policy_for("instrument") == "auto"
    defaults = AudioSettings()
    assert (defaults.audition_seconds, defaults.audition_engine) == (6.0, "auto")
