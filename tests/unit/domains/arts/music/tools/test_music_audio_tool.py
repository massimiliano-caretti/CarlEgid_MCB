"""
L5.3c - the music_audio tool (engine/domains/arts/music/tools/audio.py) with the external programs faked (ffmpeg,
Demucs and Basic Pitch never start; the fake writes the files they would write):

  - practice: the output name per option, the format chosen, the ffmpeg engine reported; ffmpeg missing / failing
    (its own empty output removed);
  - master: two-pass loudness, a platform target, the note when the target is not reached;
  - process: the filter chain with and without a loudness target;
  - stems / karaoke: the Demucs model required on disk, the stems listed, the backing track; Demucs failing;
  - to_midi: the transcribed MIDI summarised; Basic Pitch failing; an unknown action; the agent's Python.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core.settings import MusicSettings
from engine.domains.arts.music import MusicError, practice
from engine.domains.arts.music.tools import audio
from engine.domains.arts.music.tools import common

MEASURED = {"input_i": "-20.5", "input_tp": "-3.1", "input_lra": "6.0", "input_thresh": "-31.0",
            "target_offset": "0.2"}


class Programs:
    """The fake process runner: writes the output file of an ffmpeg command, the stems / MIDI of the others."""

    def __init__(self, after_lufs="-14.1", returncode=0, write=True, stderr=""):
        self.commands = []
        self.after_lufs, self.returncode, self.write, self.stderr = after_lufs, returncode, write, stderr

    def __call__(self, command, prefix, timeout_s):
        self.commands.append(command)
        stderr = self.stderr
        if "-f" in command and command[-1] == "-":                        # a loudnorm measurement
            measured_file = Path(command[command.index("-i") + 1])
            values = dict(MEASURED, input_i=self.after_lufs) if measured_file.parent.name == "outputs" else MEASURED
            stderr = "frame info\n" + json.dumps(values)
        elif "demucs" in command and self.write:
            folder = Path(command[command.index("-o") + 1]) / practice.DEMUCS_MODEL / Path(command[-1]).stem
            folder.mkdir(parents=True)
            for stem in (("vocals", "no_vocals") if "--two-stems=vocals" in command else ("drums", "bass")):
                (folder / f"{stem}.wav").write_bytes(b"RIFF")
        elif "-c" in command and self.write:                             # Basic Pitch
            _midi(Path(command[-2]) / "song_basic_pitch.mid")
        elif self.write:
            Path(command[-1]).write_bytes(b"audio")
        return subprocess.CompletedProcess(command, self.returncode, stdout="", stderr=stderr)


def _midi(path: Path) -> None:
    from engine.formats.midi.score import parse_score, score_to_midi
    from engine.formats.midi.smf import write_midi

    write_midi(score_to_midi(parse_score({"tempo": 120, "key": "C major", "tracks": [
        {"name": "Voice", "instrument": "piano", "sequence": "C4:1 D4:1 E4:2"}]})), path)


@pytest.fixture
def song(tmp_path):
    path = tmp_path / "Song.wav"
    path.write_bytes(b"RIFF....WAVE")
    return path


@pytest.fixture
def context(tmp_path, monkeypatch):
    settings = SimpleNamespace(music=MusicSettings(), agent=SimpleNamespace(python_executable="/opt/py/bin/python"))
    monkeypatch.setattr(audio, "_path", lambda arguments, context: Path(arguments["path"]))
    for module in (audio, common):
        monkeypatch.setattr(module, "_ffmpeg", lambda context: "/usr/bin/ffmpeg", raising=False)
        monkeypatch.setattr(module, "_prefix", lambda context, program, readable: None, raising=False)
    monkeypatch.setattr(audio, "_require", lambda context, keys: "")
    monkeypatch.setattr(practice, "ffmpeg_filters", lambda program: frozenset({"rubberband", "loudnorm", "highpass", "acompressor"}))
    return SimpleNamespace(services=SimpleNamespace(settings=settings), workspace=tmp_path / "ws", user_id=None)


def programs(monkeypatch, **options) -> Programs:
    fake = Programs(**options)
    monkeypatch.setattr(common, "_run", fake)
    return fake


def run(arguments, context):
    return asyncio.run(audio.MusicAudioTool().run(arguments, context))


def test_practice_names_the_file_by_its_options(monkeypatch, context, song):
    fake = programs(monkeypatch)
    result = run({"action": "practice", "path": str(song), "tempo": 0.8, "semitones": -2, "start": 1, "end": 3,
                  "repeat": 2, "format": "flac"}, context)
    data = json.loads(result.output)
    assert result.ok and Path(data["file"]).name == "Song_80pct_-2st_loop.flac"
    assert data["tempo"] == 0.8 and data["semitones"] == -2 and "rubberband" in data["engine"].lower()
    assert result.files == [Path(data["file"])] and fake.commands[0][0] == "/usr/bin/ffmpeg"
    plain = json.loads(run({"action": "practice", "path": str(song), "format": "xyz"}, context).output)
    assert Path(plain["file"]).name == "Song.wav"                          # unknown format: WAV


def test_practice_needs_ffmpeg_and_reports_its_failure(monkeypatch, context, song):
    monkeypatch.setattr(audio, "_require", lambda context, keys: "FFmpeg is not installed: ask the user")
    missing = run({"action": "practice", "path": str(song)}, context)
    assert not missing.ok and "not installed" in missing.output
    monkeypatch.setattr(audio, "_require", lambda context, keys: "")

    class EmptyOutput(Programs):
        def __call__(self, command, prefix, timeout_s):
            Path(command[-1]).write_bytes(b"")
            return subprocess.CompletedProcess(command, 0, "", "  Invalid data found\n")

    monkeypatch.setattr(common, "_run", EmptyOutput())
    failed = run({"action": "practice", "path": str(song), "tempo": 1.25}, context)
    assert not failed.ok and failed.output == "ERROR: ffmpeg failed: Invalid data found"
    assert list((context.workspace / "outputs").iterdir()) == []         # our empty output removed
    programs(monkeypatch, returncode=3, write=False)
    assert run({"action": "practice", "path": str(song)}, context).output == "ERROR: ffmpeg failed: 3"


def test_master_two_passes_to_a_platform(monkeypatch, context, song):
    fake = programs(monkeypatch)
    result = run({"action": "master", "path": str(song), "platform": "Spotify"}, context)
    data = json.loads(result.output)
    assert result.ok and data["target"].startswith("spotify") and data["note"] == ""
    assert data["before"]["integrated_lufs"] == -20.5 and data["after"]["integrated_lufs"] == -14.1
    assert "_raw" not in data["after"] and "LUFS" in Path(data["file"]).name
    second_pass = fake.commands[1]
    assert any("measured_I=-20.5" in part for part in second_pass) and "48000" in second_pass


def test_master_notes_a_missed_target(monkeypatch, context, song):
    programs(monkeypatch, after_lufs="-17.0")
    data = json.loads(run({"action": "master", "path": str(song), "lufs": -14}, context).output)
    assert data["target"] == "-14 LUFS" and "not reached within 1 LU" in data["note"]
    bad = run({"action": "master", "path": str(song), "lufs": -2}, context)
    assert not bad.ok and "between -40 and -5" in bad.output


def test_process_chain_with_and_without_loudness(monkeypatch, context, song):
    fake = programs(monkeypatch)
    options = {"highpass_hz": 80, "compress": {"ratio": 4}}
    plain = json.loads(run({"action": "process", "path": str(song), "options": options}, context).output)
    assert plain["filters"][0] == "highpass=f=80" and "-af" in fake.commands[0] and set(plain["loudness"]) == {"after"}
    assert Path(plain["file"]).name == "Song_processed.wav"
    nothing = run({"action": "process", "path": str(song), "options": "not a dict"}, context)
    assert not nothing.ok and "nothing to do" in nothing.output
    loud = json.loads(run({"action": "process", "path": str(song), "options": options, "platform": "youtube"},
                          context).output)
    assert set(loud["loudness"]) == {"target", "before_with_chain", "after"}
    assert loud["loudness"]["before_with_chain"]["integrated_lufs"] == -20.5


def test_process_refuses_filters_the_ffmpeg_build_lacks(monkeypatch, context, song):
    programs(monkeypatch)
    monkeypatch.setattr(practice, "ffmpeg_filters", lambda program: frozenset({"loudnorm"}))
    result = run({"action": "process", "path": str(song), "options": {"highpass_hz": 80}}, context)
    assert not result.ok and "lacks the filter(s): highpass" in result.output


def test_stems_need_the_model_on_disk(monkeypatch, context, song, tmp_path):
    monkeypatch.setenv("TORCH_HOME", str(tmp_path / "torch"))
    fake = programs(monkeypatch)
    refused = run({"action": "stems", "path": str(song)}, context)
    assert not refused.ok and "never downloads" in refused.output and "/opt/py/bin/python -m demucs" in refused.output
    assert fake.commands == []
    monkeypatch.setattr(audio, "_require", lambda context, keys: "Demucs is not installed: ask the user")
    assert "not installed" in run({"action": "karaoke", "path": str(song)}, context).output


def test_stems_and_karaoke(monkeypatch, context, song, tmp_path):
    checkpoints = tmp_path / "torch" / "hub" / "checkpoints"
    checkpoints.mkdir(parents=True)
    (checkpoints / practice.DEMUCS_SIGNATURE).write_bytes(b"weights")
    monkeypatch.setenv("TORCH_HOME", str(tmp_path / "torch"))
    fake = programs(monkeypatch)
    stems = json.loads(run({"action": "stems", "path": str(song)}, context).output)
    assert set(stems["stems"]) == {"bass", "drums"} and "backing_track" not in stems
    assert Path(stems["folder"]).name == "Song_stems" and fake.commands[0][:3] == ["/opt/py/bin/python", "-m", "demucs"]
    karaoke = run({"action": "karaoke", "path": str(song)}, context)
    data = json.loads(karaoke.output)
    assert Path(data["backing_track"]).name == "no_vocals.wav" and "lrc" in data["next"]
    assert len(karaoke.files) == 2
    programs(monkeypatch, returncode=1, write=False, stderr="out of memory")
    failed = run({"action": "stems", "path": str(song)}, context)
    assert not failed.ok and failed.output == "ERROR: Demucs failed: out of memory"


def test_to_midi(monkeypatch, context, song):
    programs(monkeypatch)
    result = run({"action": "to_midi", "path": str(song)}, context)
    data = json.loads(result.output)
    assert result.ok and data["midi"].endswith(".mid") and data["transcribed"]["range"] == "C4-E4"
    assert "mistakes" in data["next"]
    programs(monkeypatch, returncode=2, write=False, stderr="no module basic_pitch")
    assert run({"action": "to_midi", "path": str(song)}, context).output == "ERROR: Basic Pitch failed: no module basic_pitch"
    monkeypatch.setattr(audio, "_require", lambda context, keys: "Basic Pitch is not installed")
    assert not run({"action": "to_midi", "path": str(song)}, context).ok


def test_unknown_action_and_permission_summary(context, song):
    with pytest.raises(MusicError, match="action must be one of"):
        audio.MusicAudioTool().compute({"action": "dance", "path": str(song)}, context)
    summary = audio.MusicAudioTool().permission_summary({"action": "master", "path": "a.wav"})
    assert summary == "music_audio: master a.wav (new files in outputs)"


def test_agent_python(monkeypatch):
    def context_with(value):
        return SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(
            agent=SimpleNamespace(python_executable=value))))

    assert audio.agent_python(context_with("/usr/bin/python3.12")) == "/usr/bin/python3.12"
    monkeypatch.setattr(audio.shutil, "which", lambda name: f"/found/{name}" if name == "python3" else None)
    assert audio.agent_python(context_with("")) == "/found/python3"
    assert audio.agent_python(context_with("mypython")) == "mypython"
