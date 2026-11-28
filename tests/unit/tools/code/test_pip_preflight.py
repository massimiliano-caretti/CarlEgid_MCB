"""
run_shell's check before its dialog (engine/tools/code/install_check.py shell_preflight, shell_outcome.pip_requirements):
a line that only pip-installs requirement names is answered at once, never run.

The real case of 2026-11-17 (chat 00000000, FACE_TAG, trace 20261117-062158 / -080931): `pip install flask flask-cors
ultralytics opencv-python-headless torch 2>&1 | tail -30` lost 417 s and `pip install ultralytics opencv-python-headless
torch --quiet` 446 s in run_shell; the same install_package call then took 138 s.
"""

from __future__ import annotations

import asyncio
import sys
from types import SimpleNamespace

import pytest

from engine.tools.code import install_check
from engine.tools.code.execution import RunShellTool
from engine.tools.code.shell_outcome import pip_requirements


@pytest.mark.parametrize("command, names", [
    ("pip install flask flask-cors ultralytics opencv-python-headless torch 2>&1 | tail -30",
     ["flask", "flask-cors", "ultralytics", "opencv-python-headless", "torch"]),
    ("pip install ultralytics opencv-python-headless torch --quiet", ["ultralytics", "opencv-python-headless", "torch"]),
    ('cd "/home/x/PYTHON CODE/app" && python3 -m pip install "numpy<2" -q', ["numpy<2"]),
    ("pip3.11 install -U requests", ["requests"]),
    ("uv pip install rich", ["rich"]),
])
def test_a_bare_install_line_gives_its_names(command, names):
    assert pip_requirements(command) == names


@pytest.mark.parametrize("command", [
    "pip install -r requirements.txt",                   # a file, an editable install, another index: run as before
    "pip install -e .",
    "python -m pip install --index-url http://mirror foo",
    "pip install dist/pkg-1.0.whl",
    "pip install flask && python app.py",                # something else runs after it
    "pip install flask > log.txt",
    "pip list | grep flask",
    "echo pip install flask",
    "python -m pytest",
])
def test_any_other_line_runs_as_before(command):
    assert pip_requirements(command) is None


def _context(tools=("install_package",), one_python=True):
    registry = SimpleNamespace(get=lambda name: object() if name in tools else None)
    settings = SimpleNamespace(agent=SimpleNamespace(one_python=one_python))
    return SimpleNamespace(services=SimpleNamespace(tools=registry, settings=settings))


def _prepare(command, context, monkeypatch):
    monkeypatch.setattr("engine.tools.code.python_shims.interpreter", lambda context: sys.executable)
    return asyncio.run(RunShellTool().prepare({"command": command}, context))


def test_the_missing_names_are_sent_to_install_package(monkeypatch):
    text = _prepare("pip install pytest carlegid-no-such-package-xyz 2>&1 | tail -5", _context(), monkeypatch)
    assert text.startswith("pip was not run from the shell")
    assert 'packages=["carlegid-no-such-package-xyz"]' in text      # pytest is installed: only the other one
    assert "Already installed in" in text and "pytest" in text


def test_names_all_installed_are_answered_without_any_install(monkeypatch):
    text = _prepare("pip install pytest --quiet", _context(), monkeypatch)
    assert text.startswith("pip was not run: Already installed in") and "install_package" not in text


def test_without_install_package_or_for_another_line_the_shell_runs_it(monkeypatch):
    assert _prepare("pip install flask", _context(tools=()), monkeypatch) == ""
    assert _prepare("pip install -r requirements.txt", _context(), monkeypatch) == ""
    assert _prepare("ls -la", _context(), monkeypatch) == ""


@pytest.mark.parametrize("command", [
    'cd "/home/x/PYTHON CODE/FACE_TAG" && pip install flask 2>&1 | tail -5 || echo "Fallimento"',   # live 2026-11-17
    "pip install flask || true",
])
def test_a_fallback_that_only_prints_keeps_the_line_an_install(command):
    assert pip_requirements(command) == ["flask"]


def test_a_fallback_that_does_more_runs_as_before():
    assert pip_requirements("pip install flask || pip install flask2") is None
    assert pip_requirements("pip install flask || echo no; rm -rf build") is None
