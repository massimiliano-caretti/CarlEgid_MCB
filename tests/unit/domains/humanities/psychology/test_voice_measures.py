"""
The recording given to Praat (engine/domains/humanities/psychology/voice_measures.py): formats it does not read go
through FFmpeg, in the scratch folder, never over an existing file; a failed or stuck conversion is a clear error.
"""

from __future__ import annotations

import subprocess

import pytest

from engine.core.platform import processes, program_paths
from engine.domains.humanities.psychology import voice_measures


@pytest.fixture()
def clip(tmp_path, monkeypatch):
    path = tmp_path / "clip.webm"
    path.write_bytes(b"\x1aE")
    monkeypatch.setattr(program_paths, "which", lambda name: "/usr/bin/ffmpeg")
    return path


def test_a_format_praat_reads_needs_no_conversion_and_the_others_need_ffmpeg(clip, tmp_path, monkeypatch):
    assert voice_measures._wav_for(tmp_path / "a.wav", tmp_path) == tmp_path / "a.wav"
    monkeypatch.setattr(program_paths, "which", lambda name: None)
    with pytest.raises(ValueError, match="FFmpeg"):
        voice_measures._wav_for(clip, tmp_path)


def test_a_conversion_never_overwrites_an_existing_file(clip, tmp_path, monkeypatch):
    existing = tmp_path / "clip_16k.wav"
    existing.write_bytes(b"the user's own file")
    commands = []
    monkeypatch.setattr(processes, "run", lambda argv, **kwargs: commands.append(argv))
    target = voice_measures._wav_for(clip, tmp_path)
    assert target == tmp_path / "clip_16k_2.wav" and existing.read_bytes() == b"the user's own file"
    assert "-n" in commands[0] and "-y" not in commands[0]


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired(["ffmpeg"], 120),
                                   subprocess.CalledProcessError(1, ["ffmpeg"]), OSError("broken")])
def test_a_failed_conversion_is_a_clear_error(clip, tmp_path, monkeypatch, error):
    def fail(argv, **kwargs):
        raise error
    monkeypatch.setattr(processes, "run", fail)
    with pytest.raises(ValueError, match="FFmpeg"):
        voice_measures._wav_for(clip, tmp_path)
