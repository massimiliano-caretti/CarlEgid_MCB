"""
I46: optional programs found outside the PATH (tools.extra_program_dirs, a carlegid_tools conda environment), the
SoundFont folders, fluidsynth preferred for the MIDI listening WAV (midi.synth = builtin forces the built-in synth),
the doctor's "Optional programs" check.

The last tests use the programs really installed on this computer (skipped where they are missing): a MIDI rendered
by fluidsynth with a real SoundFont, a DjVu made with c44 + djvused read by the DjVu extractor through djvutxt in the
sandbox, an SPSS .sav read by carlegid_data through pyreadstat in the agent's environment.
"""

from __future__ import annotations

import os
import subprocess
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from engine.core.platform import program_paths


@pytest.fixture(autouse=True)
def fresh_cache():
    program_paths.clear_cache()
    yield
    program_paths.clear_cache()


def _tool(folder: Path, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o755)
    return path


def _conda_env(base: Path, name: str = "carlegid_tools") -> Path:
    prefix = base / "envs" / name
    (prefix / "conda-meta").mkdir(parents=True)
    (prefix / "bin").mkdir()
    return prefix


def _settings(monkeypatch, folders=(), conda_env="carlegid_tools"):
    tools = SimpleNamespace(extra_program_dirs=[str(f) for f in folders], conda_env=conda_env)
    monkeypatch.setattr(program_paths, "_tools_settings", lambda: (tools.extra_program_dirs, tools.conda_env))


# --------------------------------------------------------------------------- #
# Lookup order
# --------------------------------------------------------------------------- #

def test_path_first_then_configured_folders(tmp_path, monkeypatch):
    first, second = tmp_path / "a", tmp_path / "b"
    _tool(second, "djvutxt")
    _tool(first, "djvutxt")
    _settings(monkeypatch, [first, second])
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert program_paths.which("djvutxt") == str(first / "djvutxt")
    # a program on the PATH always wins over the extra folders (a conda env never shadows the system's tools)
    system = tmp_path / "system"
    _tool(system, "djvutxt")
    monkeypatch.setenv("PATH", str(system))
    assert program_paths.which("djvutxt") == str(system / "djvutxt")
    assert program_paths.which("not-a-program") is None


def test_non_executable_files_and_missing_folders_are_ignored(tmp_path, monkeypatch):
    folder = tmp_path / "x"
    folder.mkdir()
    (folder / "fluidsynth").write_text("data")             # not executable
    _settings(monkeypatch, [folder, tmp_path / "missing"])
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert program_paths.which("fluidsynth") is None
    assert program_paths.extra_program_dirs() == [folder.resolve()]


def test_conda_env_detected_in_the_usual_bases_unless_turned_off(tmp_path, monkeypatch):
    base = tmp_path / "miniforge3"
    prefix = _conda_env(base)
    _tool(prefix / "bin", "fluidsynth")
    monkeypatch.setattr(program_paths, "CONDA_BASES", (str(tmp_path / "anaconda3"), str(base)))
    for variable in ("CONDA_EXE", "MAMBA_EXE", "MAMBA_ROOT_PREFIX", "CONDA_ROOT", "CONDA_PREFIX"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    _settings(monkeypatch)
    monkeypatch.setenv("CARLEGID_PROGRAM_AUTODETECT", "1")
    assert program_paths.conda_env_prefix("carlegid_tools") == prefix
    assert program_paths.which("fluidsynth") == str((prefix / "bin" / "fluidsynth").resolve())
    # another name, or "" (detection off), or the process switch
    program_paths.clear_cache()
    _settings(monkeypatch, conda_env="")
    assert program_paths.which("fluidsynth") is None
    program_paths.clear_cache()
    _settings(monkeypatch)
    monkeypatch.setenv("CARLEGID_PROGRAM_AUTODETECT", "0")
    assert program_paths.which("fluidsynth") is None


def test_conda_base_from_conda_exe(tmp_path, monkeypatch):
    base = tmp_path / "somewhere" / "conda"
    prefix = _conda_env(base)
    monkeypatch.setattr(program_paths, "CONDA_BASES", ())
    for variable in ("MAMBA_EXE", "MAMBA_ROOT_PREFIX", "CONDA_ROOT", "CONDA_PREFIX"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("CONDA_EXE", str(base / "bin" / "conda"))
    assert program_paths.conda_env_prefix("carlegid_tools") == prefix


def test_settings_section_defaults_and_yaml():
    import yaml

    from engine.core.settings import PROJECT_ROOT, ToolsSettings

    assert ToolsSettings().extra_program_dirs == [] and ToolsSettings().conda_env == "carlegid_tools"
    raw = yaml.safe_load((PROJECT_ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    assert raw["tools"] == {"extra_program_dirs": [], "conda_env": "carlegid_tools"}
    assert raw["midi"]["synth"] == "auto"


# --------------------------------------------------------------------------- #
# Every optional-program lookup uses it
# --------------------------------------------------------------------------- #

def test_callers_find_programs_in_the_extra_folders(tmp_path, monkeypatch):
    from engine.formats.common import programs as format_programs
    from engine.formats.mesh3d import programs
    from engine.formats.midi import render
    from engine.tools.files import inspect as archive_tools

    folder = tmp_path / "tools"
    for name in ("djvutxt", "fluidsynth", "blender", "lzip", "prusa-slicer"):
        _tool(folder, name)
    _settings(monkeypatch, [folder])
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    format_programs._found.clear()
    assert format_programs.find_program("djvulibre") == str((folder / "djvutxt").resolve())   # the env may be a link
    assert render.find_fluidsynth() == str(folder / "fluidsynth")
    assert programs.find_blender() == str(folder / "blender")
    assert programs.find_slicer() == ("prusa", str(folder / "prusa-slicer"))
    assert {row["name"]: row["available"] for row in archive_tools.archive_backends()}["lzip"] is True
    format_programs._found.clear()


def test_sandbox_binds_the_whole_conda_env_of_a_program_in_home(tmp_path, monkeypatch):
    from engine.formats.common import programs as format_programs

    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    prefix = _conda_env(tmp_path / "miniforge3")
    program = _tool(prefix / "bin", "djvutxt")
    assert format_programs._program_folders(str(program)) == [prefix]
    plain = _tool(tmp_path / "apps" / "bin", "tool")
    (tmp_path / "apps" / "lib").mkdir()
    assert format_programs._program_folders(str(plain)) == [plain.parent, tmp_path / "apps" / "lib"]
    assert format_programs._program_folders("/usr/bin/true") == []


# --------------------------------------------------------------------------- #
# SoundFonts and the MIDI renderer
# --------------------------------------------------------------------------- #

def test_soundfont_folders_prefer_general_midi_names(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_PROGRAM_AUTODETECT", "1")
    one, two = tmp_path / "sf2", tmp_path / "user"
    (one / "sub").mkdir(parents=True)
    two.mkdir()
    (one / "huge_other.sf2").write_bytes(b"x" * 5000)
    (one / "sub" / "FluidR3_GM.sf2").write_bytes(b"x" * 10)
    (two / "MuseScore_General.sf3").write_bytes(b"x" * 20)
    (two / "notes.txt").write_text("no")
    monkeypatch.setattr(program_paths, "SOUNDFONT_DIRS", (str(one), str(two), str(tmp_path / "missing")))
    _settings(monkeypatch, conda_env="")
    found = program_paths.find_soundfonts()
    assert [p.name for p in found] == ["MuseScore_General.sf3", "FluidR3_GM.sf2", "huge_other.sf2"]
    monkeypatch.setenv("CARLEGID_PROGRAM_AUTODETECT", "0")
    program_paths.clear_cache()
    assert program_paths.find_soundfonts() == []


def test_fluidsynth_setup_auto_and_builtin(tmp_path, monkeypatch):
    from engine.core.settings import MidiSettings
    from engine.formats.midi import render

    soundfont = tmp_path / "gm.sf2"
    soundfont.write_bytes(b"RIFF")
    monkeypatch.setattr(program_paths, "find_soundfont", lambda: soundfont)
    monkeypatch.setattr(program_paths, "which", lambda name: "/opt/fs/bin/fluidsynth" if name == "fluidsynth" else None)
    assert render.fluidsynth_setup(MidiSettings()) == (soundfont, "/opt/fs/bin/fluidsynth")
    assert render.fluidsynth_setup(MidiSettings(synth="builtin")) == (None, None)
    # a configured SoundFont that is missing is not replaced by a found one
    assert render.fluidsynth_setup(MidiSettings(soundfont=str(tmp_path / "missing.sf2"))) == (None, None)


def test_builtin_synth_forced_says_so(tmp_path, monkeypatch):
    from engine.core.settings import MidiSettings
    from engine.formats.midi import render, smf
    from engine.formats.midi import score as sc
    from engine.tools.media.midi import render_listening_wav

    monkeypatch.setattr(render.processes, "run", lambda *a, **k: pytest.fail("fluidsynth must not run"))
    midi = sc.score_to_midi(sc.parse_score({"tempo": 120, "tracks": [{"instrument": "piano", "sequence": "C4:1 E4:1"}]}))
    path = smf.write_midi(midi, tmp_path / "a.mid")
    _, note = render_listening_wav(midi, path, tmp_path / "a.wav", MidiSettings(sample_rate=8000, synth="builtin"))
    assert "built-in synthesizer" in note and "midi.synth = builtin" in note


def test_found_soundfont_without_fluidsynth_is_reported(tmp_path, monkeypatch):
    from engine.core.settings import MidiSettings
    from engine.formats.midi import smf
    from engine.formats.midi import score as sc
    from engine.tools.media.midi import render_listening_wav

    soundfont = tmp_path / "gm.sf2"
    soundfont.write_bytes(b"RIFF")
    monkeypatch.setattr(program_paths, "find_soundfont", lambda: soundfont)
    monkeypatch.setattr(program_paths, "which", lambda name: None)
    midi = sc.score_to_midi(sc.parse_score({"tempo": 120, "tracks": [{"instrument": "piano", "sequence": "C4:1"}]}))
    path = smf.write_midi(midi, tmp_path / "a.mid")
    _, note = render_listening_wav(midi, path, tmp_path / "a.wav", MidiSettings(sample_rate=8000))
    assert "gm.sf2" in note and "fluidsynth is not installed" in note


# --------------------------------------------------------------------------- #
# Doctor
# --------------------------------------------------------------------------- #

def test_doctor_optional_programs_check(tmp_path, monkeypatch):
    from engine.core.settings import MidiSettings
    from engine.maintenance import doctor
    from engine.formats.midi import render

    folder = tmp_path / "env" / "bin"
    folder.mkdir(parents=True)
    _settings(monkeypatch, [folder])
    monkeypatch.setattr(render, "fluidsynth_setup", lambda settings: (tmp_path / "gm.sf3", "/x/fluidsynth"))
    monkeypatch.setattr(doctor, "agent_has_module", lambda python, module: module == "pyreadstat")
    services = SimpleNamespace(settings=SimpleNamespace(midi=MidiSettings(), agent=SimpleNamespace(python_executable="py")))
    result = doctor.optional_programs_check(services)
    assert result["id"] == "optional_programs" and result["status"] == doctor.OK
    assert str(folder.resolve()) in result["detail"] and "gm.sf3" in result["detail"] and "pyreadstat" in result["detail"]
    monkeypatch.setattr(render, "fluidsynth_setup", lambda settings: (None, None))
    monkeypatch.setattr(doctor, "agent_has_module", lambda python, module: False)
    result = doctor.optional_programs_check(services)
    assert result["status"] == doctor.INFO and "built-in synthesizer" in result["detail"]
    assert "not installed" in result["detail"]


def test_agent_has_module_runs_the_interpreter():
    from engine.maintenance import doctor

    assert doctor.agent_has_module(sys.executable, "json") is True
    assert doctor.agent_has_module(sys.executable, "no_such_module_xyz") is False
    assert doctor.agent_has_module("/nonexistent/python", "json") is None


# --------------------------------------------------------------------------- #
# Real programs of this computer (skipped where missing)
# --------------------------------------------------------------------------- #

def _real_detection(monkeypatch):
    monkeypatch.setenv("CARLEGID_PROGRAM_AUTODETECT", "1")
    monkeypatch.setattr(program_paths, "_tools_settings", lambda: ([], "carlegid_tools"))
    program_paths.clear_cache()


def test_real_fluidsynth_renders_a_midi_with_a_soundfont(tmp_path, monkeypatch):
    from engine.core.settings import MidiSettings
    from engine.formats.midi import render, smf
    from engine.formats.midi import score as sc
    from engine.tools.media.midi import render_listening_wav

    _real_detection(monkeypatch)
    soundfont, program = render.fluidsynth_setup(MidiSettings())
    if not (soundfont and program):
        pytest.skip("fluidsynth or a SoundFont is not installed here")
    midi = sc.score_to_midi(sc.parse_score({"tempo": 120, "tracks": [
        {"instrument": "piano", "sequence": "C4:1 E4:1 G4:1 C5:1"}]}))
    path = smf.write_midi(midi, tmp_path / "song.mid")
    from engine.sandbox.core import sandbox_prefix

    # inside the task sandbox as the tools run it (network off; the MIDI, the SoundFont and the env readable)
    prefix = sandbox_prefix("task", tmp_path, extra_writable=[tmp_path], network=False,
                            readable=[path, soundfont, Path(program).resolve().parent.parent])
    target, note = render_listening_wav(midi, path, tmp_path / "song.wav", MidiSettings(sample_rate=22050), prefix=prefix)
    assert "fluidsynth" in note and soundfont.name in note, note
    with wave.open(str(target)) as handle:
        rate, frames, width, channels = (handle.getframerate(), handle.getnframes(), handle.getsampwidth(),
                                         handle.getnchannels())
        samples = np.frombuffer(handle.readframes(frames), dtype="<i2")
    seconds = frames / rate
    assert rate == 22050 and width == 2 and 1.9 <= seconds <= 10, seconds      # 4 beats at 120 bpm = 2 s + release
    assert np.abs(samples.astype(np.int32)).max() > 1000                       # not silent
    del channels


def _carlegid_tools_bin() -> Path | None:
    prefix = program_paths.conda_env_prefix("carlegid_tools")
    return prefix / "bin" if prefix else None


def test_real_djvu_text_layer_read_through_djvutxt(tmp_path, monkeypatch):
    from engine.formats.common import programs as format_programs
    from engine.knowledge.loaders.documents import load_document_full

    _real_detection(monkeypatch)
    folder = _carlegid_tools_bin()
    if folder is None or not all((folder / name).is_file() for name in ("c44", "djvused", "djvutxt")):
        pytest.skip("DjVuLibre (c44, djvused, djvutxt) is not installed here")
    width, height = 200, 100
    pixels = bytes(255 if (x // 10 + y // 10) % 2 else 0 for y in range(height) for x in range(width))
    (tmp_path / "page.pgm").write_bytes(b"P5 %d %d 255\n" % (width, height) + pixels)
    djvu = tmp_path / "book.djvu"
    subprocess.run([str(folder / "c44"), str(tmp_path / "page.pgm"), str(djvu)], check=True, capture_output=True)
    (tmp_path / "text.dsed").write_text('(page 0 0 200 100 "CarlEgid reads the DjVu text layer here")\n')
    subprocess.run([str(folder / "djvused"), str(djvu), "-e", f"select 1; set-txt {tmp_path / 'text.dsed'}", "-s"],
                   check=True, capture_output=True)
    format_programs._found.clear()
    assert format_programs.find_program("djvulibre") == str((folder / "djvutxt").resolve())   # the env may be a link
    document = load_document_full(djvu)
    format_programs._found.clear()
    assert document.extractor == "djvutxt"
    assert "CarlEgid reads the DjVu text layer here" in document.sections[0].text


def test_real_pyreadstat_reads_a_sav_in_the_agent_environment(tmp_path):
    candidates = [Path(os.path.expanduser("~/miniforge3/envs/chatbot_agent/bin/python"))]
    try:
        from engine.core.settings import get_settings

        candidates.insert(0, Path(get_settings().agent.python_executable))
    except Exception:
        pass
    from engine.maintenance.doctor import agent_has_module

    python = next((str(p) for p in candidates if p.is_file() and agent_has_module(str(p), "pyreadstat")), None)
    if python is None:
        pytest.skip("no agent environment with pyreadstat here")
    sav = tmp_path / "survey.sav"
    subprocess.run([python, "-c", "import sys, pandas as pd, pyreadstat; pyreadstat.write_sav(pd.DataFrame("
                    "{'group': [1, 2, 1], 'score': [10.5, 12.0, 9.0]}), sys.argv[1], column_labels=['Group', 'Score'], "
                    "variable_value_labels={'group': {1: 'Control', 2: 'Treatment'}})", str(sav)], check=True)
    helper = Path(__file__).resolve().parents[4] / "engine" / "sandbox" / "helpers" / "file_inspector.py"
    run = subprocess.run([python, str(helper), str(sav)], capture_output=True, text=True, check=True)
    assert "read with pyreadstat" in run.stdout and "Control" in run.stdout, run.stdout


# --------------------------------------------------------------------------- #
# ~/.local/opt programs (LilyPond...), more programs and modules in the doctor
# --------------------------------------------------------------------------- #

def test_an_app_folder_without_bin_is_searched_itself(tmp_path, monkeypatch):
    """Agent review: Fiji unpacked as ~/.local/opt/Fiji.app keeps ImageJ-linux64 at its top, never in bin."""
    opt = tmp_path / "opt"
    program = _tool(opt / "Fiji.app", "ImageJ-linux64")
    (opt / "no-bin-here").mkdir()
    monkeypatch.setattr(program_paths, "LOCAL_OPT", str(opt))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    _settings(monkeypatch, conda_env="")
    monkeypatch.setenv("CARLEGID_PROGRAM_AUTODETECT", "1")
    assert program_paths.local_opt_dirs() == [opt / "Fiji.app"]
    assert program_paths.which("ImageJ-linux64") == str(program.resolve())


def test_the_fiji_hint_names_the_folder_that_is_searched():
    """Agent review I181: the Windows hint said %LOCALAPPDATA%\\Fiji.app, a folder never searched; it now names
    ~/.local/opt (%USERPROFILE%\\.local\\opt on Windows), the folder local_opt_dirs searches on every system."""
    from engine.domains.framework import registry

    fiji = next(dep for dep in registry.get("biology").dependencies if dep.key == "fiji")
    assert program_paths.LOCAL_OPT == "~/.local/opt"
    assert "~/.local/opt/Fiji.app" in fiji.install["any"] and "%USERPROFILE%\\.local\\opt\\Fiji.app" in fiji.install["any"]
    assert "LOCALAPPDATA" not in fiji.install["any"] and "ImageJ-win64.exe" in fiji.target


def test_local_opt_bin_folders_are_searched_after_the_path(tmp_path, monkeypatch):
    from engine.formats.common import programs as format_programs

    opt = tmp_path / "opt"
    program = _tool(opt / "lilypond-2.24.4" / "bin", "lilypond")
    (opt / "lilypond-2.24.4" / "share").mkdir()
    (opt / "no-bin-here").mkdir()
    monkeypatch.setattr(program_paths, "LOCAL_OPT", str(opt))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    _settings(monkeypatch, conda_env="")
    monkeypatch.setenv("CARLEGID_PROGRAM_AUTODETECT", "1")
    assert program_paths.local_opt_dirs() == [opt / "lilypond-2.24.4" / "bin"]
    assert program_paths.which("lilypond") == str(program.resolve())
    # the sandbox binds the whole unpacked program (its share / lib / libexec folders), not only bin
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    assert format_programs._program_folders(str(program)) == [opt / "lilypond-2.24.4"]
    program_paths.clear_cache()
    monkeypatch.setenv("CARLEGID_PROGRAM_AUTODETECT", "0")
    assert program_paths.which("lilypond") is None


def test_doctor_lists_found_programs_and_engine_modules(tmp_path, monkeypatch):
    from engine.core.settings import MidiSettings
    from engine.maintenance import doctor

    folder = tmp_path / "bin"
    _tool(folder, "dot")
    _tool(folder, "lilypond")
    _settings(monkeypatch, [folder])
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(doctor, "agent_has_module", lambda python, module: True)
    services = SimpleNamespace(settings=SimpleNamespace(midi=MidiSettings(synth="builtin"),
                                                        agent=SimpleNamespace(python_executable="py")))
    detail = doctor.optional_programs_check(services)["detail"]
    assert f"Graphviz {folder / 'dot'}" in detail and f"LilyPond {folder / 'lilypond'}" in detail
    assert "Not found: FluidSynth, DjVuLibre, readpst, ffmpeg, Blender" in detail
    assert "pillow-heif" in detail and "rawpy" in detail and "midi.synth = builtin" in detail


def test_real_programs_of_this_computer_in_the_doctor(monkeypatch):
    from engine.core.settings import MidiSettings
    from engine.maintenance import doctor

    _real_detection(monkeypatch)
    if not program_paths.which("dot") and not program_paths.which("lilypond"):
        pytest.skip("neither Graphviz nor LilyPond is installed here")
    services = SimpleNamespace(settings=SimpleNamespace(midi=MidiSettings(),
                                                        agent=SimpleNamespace(python_executable=sys.executable)))
    detail = doctor.optional_programs_check(services)["detail"]
    for command, label in doctor.OPTIONAL_PROGRAMS:
        if program_paths.which(command):
            assert f"{label} {program_paths.which(command)}" in detail
