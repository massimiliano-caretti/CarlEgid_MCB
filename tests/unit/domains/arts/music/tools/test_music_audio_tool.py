"""
L5.3c - the music_audio tool (engine/domains/arts/music/tools/audio.py) with the external programs faked (ffmpeg,
the separation helper and Basic Pitch never start; the fake writes the files they would write):

  - practice: the output name per option, the format chosen, the ffmpeg engine reported; ffmpeg missing / failing
    (its own empty output removed);
  - master: two-pass loudness, a platform target, the note when the target is not reached;
  - process: the filter chain with and without a loudness target;
  - stems / karaoke: separate_audio's core (engine/tools/media/separation.py): its environment and models required
    on disk, htdemucs stems / BS-RoFormer backing track listed, a failure removing the new folder;
  - to_midi: the transcribed MIDI summarised; Basic Pitch failing; an unknown action; the agent's Python.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core.settings import AudioSettings, MusicSettings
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
        elif command[1].endswith("audio_separation.py"):
            folder, mode, stem = Path(command[3]), command[4], command[-1]
            names = ("vocals", "instrumental") if mode == "vocals" else ("vocals", "drums", "bass", "other")
            files = [folder / f"{stem}_{name}.wav" for name in names] if self.write else []
            for path in files:
                path.write_bytes(b"RIFF")
            result = {"ok": True, "files": [str(f) for f in files]} if self.write else {"ok": False, "error": stderr}
            return subprocess.CompletedProcess(command, self.returncode, stdout="@@RESULT " + json.dumps(result),
                                               stderr=stderr)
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
    python = tmp_path / "media_env" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("")
    settings = SimpleNamespace(music=MusicSettings(), agent=SimpleNamespace(python_executable="/opt/py/bin/python"),
                               audio=AudioSettings(separation_python=str(python),
                                                   separation_models_dir=str(tmp_path / "models")))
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


def _models(root: Path) -> None:
    for name in ("BS-RoFormer-vocals/model_bs_roformer_ep_317_sdr_12.9755.ckpt",
                 "BS-RoFormer-vocals/model_bs_roformer_ep_317_sdr_12.9755.yaml",
                 "htdemucs/htdemucs.yaml", "htdemucs/955717e8-8726e21a.th"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"weights")


def test_stems_need_the_environment_and_the_models_on_disk(monkeypatch, context, song, tmp_path):
    fake = programs(monkeypatch)
    refused = run({"action": "stems", "path": str(song)}, context)
    assert not refused.ok and "never downloads" in refused.output and "htdemucs.yaml" in refused.output
    assert fake.commands == []
    _models(tmp_path / "models")
    context.services.settings.audio.separation_python = str(tmp_path / "nowhere" / "python")
    missing = run({"action": "karaoke", "path": str(song)}, context)
    assert not missing.ok and "environment is not installed" in missing.output and fake.commands == []


def test_stems_and_karaoke_run_the_separation_core(monkeypatch, context, song, tmp_path):
    _models(tmp_path / "models")
    fake = programs(monkeypatch)
    stems = json.loads(run({"action": "stems", "path": str(song)}, context).output)
    assert set(stems["stems"]) == {"vocals", "drums", "bass", "other"} and "backing_track" not in stems
    assert Path(stems["folder"]).name == "Song_stems" and stems["model"].startswith("htdemucs")
    command = fake.commands[0]
    assert command[1].endswith("audio_separation.py") and command[4] == "stems" and command[6:8] == ["cpu", "fast"]
    assert "licence unclear" in stems["licence"]
    karaoke = run({"action": "karaoke", "path": str(song)}, context)
    data = json.loads(karaoke.output)
    assert Path(data["backing_track"]).name == "Song_instrumental.wav" and "lrc" in data["next"]
    assert len(karaoke.files) == 2 and fake.commands[1][4] == "vocals" and "BS-RoFormer" in data["model"]
    programs(monkeypatch, returncode=1, write=False, stderr="out of memory")
    failed = run({"action": "stems", "path": str(song)}, context)
    assert not failed.ok and failed.output == "ERROR: the separation failed: out of memory"
    assert not (song.parent / "ws" / "outputs" / "Song_stems_2").exists()      # the failed run's folder is gone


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
