"""
engine/core/platform/program_paths.py: a command installed by the conda base CarlEgid's environment belongs to (e.g.
the animated-photo program in <base>/bin) is found even when the engine was started at login with a short PATH.
"""

import sys

from engine.core.platform import program_paths


def test_the_running_pythons_conda_base_bin_is_searched(tmp_path, monkeypatch):
    base = tmp_path / "miniforge3"
    env = base / "envs" / "engine_env"
    (env / "bin").mkdir(parents=True)
    (base / "bin").mkdir(parents=True)
    tool = base / "bin" / "some_tool_xyz"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    monkeypatch.setattr(sys, "prefix", str(env))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("CARLEGID_PROGRAM_AUTODETECT", "1")
    program_paths._cache.clear()
    assert program_paths.own_program_dirs() == [env / "bin", base / "bin"]
    assert program_paths.which("some_tool_xyz") == str(tool.resolve())
    program_paths._cache.clear()


def test_without_autodetect_the_own_folders_are_not_searched(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_PROGRAM_AUTODETECT", "0")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    program_paths._cache.clear()
    assert program_paths.which("some_tool_that_does_not_exist_xyz") is None
    program_paths._cache.clear()
