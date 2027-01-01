"""INST-CLEAN: the clean-machine install script, checked through its dry run only (it never starts a container here)."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci" / "clean_install_linux.sh"

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="bash is needed to run the script")


def _run(tmp_path: Path, *args: str) -> tuple[subprocess.CompletedProcess, Path]:
    marker = tmp_path / "docker-called"
    fake = tmp_path / "docker"
    fake.write_text(f'#!/usr/bin/env bash\necho "$@" >> "{marker}"\n', encoding="utf-8")
    fake.chmod(0o755)
    done = subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, timeout=60,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "CARLEGID_DOCKER": str(fake)})
    return done, marker


def _section(text: str, start: str, end: str | None) -> str:
    body = text.split(start, 1)[1]
    return body.split(end, 1)[0] if end else body


def test_the_dry_run_shows_the_plan_and_never_calls_docker(tmp_path):
    done, marker = _run(tmp_path, "--dry-run")
    assert done.returncode == 0, done.stderr
    assert not marker.exists()                                   # no container, no image pull, nothing downloaded
    out = done.stdout
    assert "LINUX/install.sh --yes --no-models --no-llamacpp --no-start" in out
    assert "/api/health" in out and "stop_carlegid.sh" in out and "leftovers" in out
    assert "useradd" in out and "never mounted" in out and "no port published" in out


def test_the_two_inner_scripts_are_valid_bash(tmp_path):
    out = _run(tmp_path, "--dry-run")[0].stdout
    for script in (_section(out, "--- 1. as root ---", "--- 2."), _section(out, "(sudo without password", None)):
        body = script.split("\n", 1)[1]
        assert subprocess.run(["bash", "-n"], input=body, text=True, capture_output=True).returncode == 0


def test_without_a_mode_or_with_an_unknown_option_it_refuses(tmp_path):
    for args in ((), ("--yes",)):
        done, marker = _run(tmp_path, *args)
        assert done.returncode == 2
        assert not marker.exists()
