"""
separate_audio and its core (engine/tools/media/separation.py), the helper's own checks
(engine/sandbox/helpers/audio_separation.py), its keyword offer and the Media studio's Separate action. The program
never starts: a fake runner writes the files the helper would write.

  - what is missing (the environment, each mode's model files) is said, never downloaded, nothing started;
  - a run: the helper's command (mode, device, quality), the stems by name, a new folder per run, the licence
    warning on the first separation of an account only, the short reminder always;
  - a failure, a time-out or an error of the program: the run's own new folder is removed;
  - the device: the CPU unless the GPU is free with room (then shared GPU use); the setting forces either;
  - the helper refuses bad arguments and needs the BS-RoFormer .yaml beside its checkpoint;
  - "separa la voce da questo brano" offers the tool; the Media studio calls it with mode and quality.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core.settings import AudioSettings
from engine.tools.media import separation
from engine.tools.media.separation import SeparateAudioTool

MODEL_FILES = ("BS-RoFormer-vocals/model_bs_roformer_ep_317_sdr_12.9755.ckpt",
               "BS-RoFormer-vocals/model_bs_roformer_ep_317_sdr_12.9755.yaml",
               "htdemucs/htdemucs.yaml", "htdemucs/955717e8-8726e21a.th")


def _settings(tmp_path, models=True, env=True, device="auto"):
    python = tmp_path / "media_env" / "bin" / "python"
    if env:
        python.parent.mkdir(parents=True, exist_ok=True)
        python.write_text("")
    root = tmp_path / "models"
    for name in MODEL_FILES if models else ():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"weights")
    return SimpleNamespace(audio=AudioSettings(separation_python=str(python), separation_device=device),
                           paths=SimpleNamespace(models_dir=root, data_dir=tmp_path / "data"))


class FakeRunner:
    """Writes <folder>/<stem>_<part>.wav as the helper would, and its @@RESULT line."""

    def __init__(self, returncode=0, error="", raises=None):
        self.commands = []
        self.returncode, self.error, self.raises = returncode, error, raises

    def __call__(self, command):
        self.commands.append(command)
        if self.raises is not None:
            raise self.raises
        folder, mode, stem = Path(command[3]), command[4], command[-1]
        if self.error:
            return subprocess.CompletedProcess(command, self.returncode,
                                               stdout="@@RESULT " + json.dumps({"ok": False, "error": self.error}))
        (folder / "partial.wav").write_bytes(b"x")
        files = [folder / f"{stem}_{name}.wav" for name in separation.STEM_NAMES[mode]]
        for path in files:
            path.write_bytes(b"RIFF")
        return subprocess.CompletedProcess(command, self.returncode, stderr="", stdout="@@STAGE separating\n@@RESULT "
                                           + json.dumps({"ok": True, "files": [str(p) for p in files]}))


def _context(tmp_path, settings):
    statuses = []

    async def status(text):
        statuses.append(text)

    return SimpleNamespace(services=SimpleNamespace(settings=settings), workspace=tmp_path / "ws",
                           code_root=tmp_path, status=status, user_id=None, statuses=statuses)


@pytest.fixture
def song(tmp_path):
    path = tmp_path / "My Song.mp3"
    path.write_bytes(b"ID3....")
    return path


def _run_tool(monkeypatch, context, arguments, runner):
    async def cpu(services, model):
        return "cpu", contextlib.nullcontext()

    monkeypatch.setattr(separation, "choose_device", cpu)
    monkeypatch.setattr(SeparateAudioTool, "_runner", staticmethod(lambda *args: runner))
    (context.workspace / "outputs").mkdir(parents=True, exist_ok=True)
    return asyncio.run(SeparateAudioTool().run(arguments, context))


def test_what_is_missing_is_said_and_nothing_starts(tmp_path, monkeypatch, song):
    settings = _settings(tmp_path, models=False)
    assert "never downloads" in separation.problem(settings, "vocals")
    assert "htdemucs.yaml" in separation.problem(settings, "stems")
    runner = FakeRunner()
    refused = _run_tool(monkeypatch, _context(tmp_path, settings), {"file": str(song), "mode": "stems"}, runner)
    assert not refused.ok and "BS-RoFormer" not in refused.output and runner.commands == []
    no_env = _settings(tmp_path / "other", env=False)
    assert "environment is not installed" in separation.problem(no_env, "vocals")
    assert separation.problem(_settings(tmp_path / "full"), "vocals") == ""
    configured = SimpleNamespace(audio=AudioSettings(separation_models_dir=str(tmp_path / "mine")), paths=None)
    assert separation.model_for(configured, "stems").file == tmp_path / "mine" / "htdemucs" / "htdemucs.yaml"


def test_a_run_makes_new_files_and_warns_about_the_licence_once(tmp_path, monkeypatch, song):
    context = _context(tmp_path, _settings(tmp_path))
    runner = FakeRunner()
    first = _run_tool(monkeypatch, context, {"file": str(song)}, runner)
    data = json.loads(first.output)
    assert first.ok and set(data["stems"]) == {"vocals", "instrumental"} and data["quality"] == "fast"
    assert Path(data["folder"]).name == "My_Song_vocals" and data["device"] == "cpu"
    assert [p.name for p in first.files] == ["My_Song_vocals.wav", "My_Song_instrumental.wav"]
    assert "LICENCE WARNING" in data["licence_warning"] and "non-commercial" in data["licence"]
    command = runner.commands[0]
    assert command[1].endswith("audio_separation.py") and command[2] == str(song)
    assert command[4:8] == ["vocals", str(tmp_path / "models" / "BS-RoFormer-vocals" /
                                          "model_bs_roformer_ep_317_sdr_12.9755.ckpt"), "cpu", "fast"]
    assert any("BS-RoFormer" in text and "CPU" in text for text in context.statuses)
    second = _run_tool(monkeypatch, context, {"file": str(song), "mode": "stems", "quality": "best"}, runner)
    data = json.loads(second.output)
    assert set(data["stems"]) == {"vocals", "drums", "bass", "other"} and data["quality"] == "best"
    assert "licence_warning" not in data and Path(data["folder"]).name == "My_Song_stems"
    assert runner.commands[1][5].endswith("htdemucs.yaml")


def test_failures_remove_the_runs_own_folder(tmp_path, monkeypatch, song):
    context = _context(tmp_path, _settings(tmp_path))
    outputs = tmp_path / "ws" / "outputs"
    failed = _run_tool(monkeypatch, context, {"file": str(song)}, FakeRunner(returncode=1, error="CUDA out of memory"))
    assert not failed.ok and "the separation failed: CUDA out of memory" in failed.output
    late = _run_tool(monkeypatch, context, {"file": str(song)},
                     FakeRunner(raises=subprocess.TimeoutExpired(["python"], 3600)))
    assert not late.ok and "did not finish in 3600 s" in late.output
    broken = _run_tool(monkeypatch, context, {"file": str(song)}, FakeRunner(returncode=0, error="no files"))
    assert not broken.ok
    assert list(outputs.iterdir()) == []                   # nothing of the failed runs is left


def test_bad_arguments_and_a_missing_file(tmp_path, monkeypatch, song):
    context = _context(tmp_path, _settings(tmp_path))
    assert "mode must be" in _run_tool(monkeypatch, context, {"file": str(song), "mode": "drums"}, FakeRunner()).output
    assert "file not found" in _run_tool(monkeypatch, context, {"file": "nope.wav"}, FakeRunner()).output


class _Gpu:
    def __init__(self, busy=False, holders=()):
        self.generation_busy, self.background_holders, self.shared_calls = busy, list(holders), 0

    def shared(self):
        self.shared_calls += 1
        return contextlib.nullcontext()


@pytest.mark.parametrize("device,gpu,free_mb,expected", [
    ("auto", None, 8000, "cpu"),
    ("cpu", _Gpu(), 8000, "cpu"),
    ("auto", _Gpu(busy=True), 8000, "cpu"),
    ("auto", _Gpu(holders=["finetune"]), 8000, "cpu"),
    ("auto", _Gpu(), 1000, "cpu"),
    ("auto", _Gpu(), 6000, "cuda"),
    ("cuda", _Gpu(), 1000, "cuda"),
])
def test_the_device_is_the_gpu_only_when_it_is_free(tmp_path, monkeypatch, device, gpu, free_mb, expected):
    from engine.llm.residency import gpu_memory

    async def memory():
        return gpu_memory.GpuMemory(8000, 8000 - free_mb, free_mb, True)

    monkeypatch.setattr(gpu_memory, "query_gpu_memory", memory)
    settings = _settings(tmp_path, device=device)
    services = SimpleNamespace(settings=settings, ollama=SimpleNamespace(gpu=gpu) if gpu else None)
    chosen, _slot = asyncio.run(separation.choose_device(services, separation.model_for(settings, "vocals")))
    assert chosen == expected
    assert (gpu.shared_calls if gpu else 0) == (1 if expected == "cuda" else 0)
    assert separation.quality_for("auto", chosen) == ("best" if expected == "cuda" else "fast")


def _helper():
    spec = importlib.util.spec_from_file_location("audio_separation_helper", separation.HELPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_helper_checks_its_arguments_and_the_roformer_config(tmp_path, capsys):
    helper = _helper()
    assert helper.STEMS == separation.STEM_NAMES
    assert helper.main(["x", "a.wav", str(tmp_path), "karaoke", "m.ckpt", "cpu", "fast", "a"]) == 2
    assert '"ok": false' in capsys.readouterr().out
    checkpoint = tmp_path / "model.ckpt"
    with pytest.raises(FileNotFoundError):
        helper.local_model("vocals", str(checkpoint))
    checkpoint.with_suffix(".yaml").write_text("audio: {}")
    assert helper.local_model("vocals", str(checkpoint))[0] == "MDXC"
    assert helper.local_model("stems", str(tmp_path / "htdemucs.yaml"))[:2] == ("Demucs", "Demucs v4: htdemucs")


@pytest.mark.parametrize("text,offered", [
    ("separa la voce da questo brano", True), ("togli la batteria dalla canzone", True),
    ("remove the vocals from this song", True), ("split the track into stems", True),
    ("fammi una base karaoke", True), ("séparer la voix de la musique", True),
    ("che tempo fa domani", False), ("the stem of the word", False), ("rimuovi il file vecchio", False),
])
def test_a_request_to_separate_offers_the_tool(text, offered):
    from engine.agents.tool_choice.tool_selector.keywords import KEYWORD_ONLY_TOOLS, keyword_tool_names

    assert "separate_audio" in KEYWORD_ONLY_TOOLS
    assert ("separate_audio" in keyword_tool_names(text.lower())) is offered


def test_the_media_studio_calls_the_general_tool(tmp_path):
    from engine.api.media_studio import readiness
    from engine.api.media_studio.operations import OPERATIONS, arguments

    karaoke, stems = OPERATIONS["separate_karaoke"], OPERATIONS["separate_stems"]
    assert karaoke.tool == stems.tool == "separate_audio" and not karaoke.agent and karaoke.gpu == ""
    assert arguments(karaoke, {"quality": "best"}, {"file": "/x/song.wav"}) == \
        {"mode": "vocals", "quality": "best", "file": "/x/song.wav"}
    assert arguments(stems, {}, {"file": "/x/song.wav"}) == {"mode": "stems", "file": "/x/song.wav"}
    services = SimpleNamespace(settings=_settings(tmp_path, models=False))
    assert "not on this computer" in readiness._missing(services, "separation_vocals")
    assert readiness._missing(SimpleNamespace(settings=_settings(tmp_path / "ok")), "separation_stems") == ""


def test_the_helper_gets_real_paths_through_symbolic_links(tmp_path, song):
    settings = _settings(tmp_path)
    (tmp_path / "linked").symlink_to(tmp_path / "models")              # e.g. ~/models -> /mnt/disk/models
    settings.audio.separation_models_dir = str(tmp_path / "linked")
    model = separation.model_for(settings, "stems")
    command = separation.helper_command(Path("/env/bin/python"), song, tmp_path, model, "cpu", "fast")
    real = (tmp_path / "models" / "htdemucs").resolve()
    assert command[5] == str(real / "htdemucs.yaml")
    assert real in [path.resolve() for path in separation.readable_paths(Path("/env/bin/python"), model, song)]
