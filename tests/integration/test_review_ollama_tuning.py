"""Review r12: scripts/install/ollama_tuning.sh --revert on Windows removes every variable, also when some were never set."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "install" / "ollama_tuning.sh"


def test_windows_revert_goes_on_when_a_variable_is_missing(tmp_path):
    if not shutil.which("bash"):
        pytest.skip("bash not installed")
    log = tmp_path / "reg.log"
    fake = tmp_path / "reg"
    # `reg delete` fails for a variable that does not exist (here: OLLAMA_KV_CACHE_TYPE)
    fake.write_text(f'#!/bin/sh\necho "$4" >> "{log}"\n[ "$4" != OLLAMA_KV_CACHE_TYPE ]\n')
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ.get('PATH', '')}"}
    result = subprocess.run(["bash", str(SCRIPT), "--method", "windows", "--revert"], capture_output=True, text=True,
                            env=env, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert log.read_text().split() == ["OLLAMA_FLASH_ATTENTION", "OLLAMA_KV_CACHE_TYPE", "OLLAMA_KEEP_ALIVE",
                                       "OLLAMA_MAX_LOADED_MODELS", "OLLAMA_NUM_PARALLEL"]
    assert "Quit Ollama" in result.stdout
