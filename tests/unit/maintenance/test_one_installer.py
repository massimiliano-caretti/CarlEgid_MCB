"""
CarlEgid's one installer (scripts/install/setup_carlegid.py; started by install.sh, "Install CarlEgid.command",
"Install CarlEgid.cmd" -> scripts/install/bootstrap.ps1): the model fits the GPU, the plan lists only what is missing
on each system with its download size, the owner's settings keep every value they have (only missing keys added), the
launchers read the installer's Python, one question (no answer = nothing changed), --dry-run runs nothing. Nothing
here downloads or creates an environment.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from argparse import Namespace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location("setup_carlegid", ROOT / "scripts" / "install" / "setup_carlegid.py")
setup = importlib.util.module_from_spec(SPEC)
sys.modules["setup_carlegid"] = setup                 # its dataclasses look their module up while being built
SPEC.loader.exec_module(setup)


def facts(system="Linux", gpu="nvidia", vram=8.0, ram=32.0, has=(), envs=()):
    return setup.Facts(system=system, machine="x86_64", ram_gb=ram, disk_free_gb=200.0, gpu=gpu, vram_gb=vram,
                       conda="/c/bin/conda", has={name: True for name in has}, envs=set(envs))


def options(**values):
    base = {"no_models": False, "model": None, "no_browser_runtime": False, "no_start": False, "profile": "full"}
    return Namespace(**{**base, **values})


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(setup, "playwright_folder", lambda system: Path("/nonexistent-playwright"))
    monkeypatch.setattr(setup, "installed_models", lambda: set())
    monkeypatch.setattr(setup, "conda_envs", lambda conda: set())
    monkeypatch.setattr(setup, "_run_text", lambda command, timeout=10: "/c" if "--base" in command else "")


def titles(steps):
    return [step.title for step in steps]


def test_the_model_fits_the_gpu():
    assert setup.recommended_model(facts(vram=8.0)) == "qwen3.5:9b"
    assert setup.recommended_model(facts(vram=4.0)) == "qwen3.5:4b"
    assert setup.recommended_model(facts(gpu="none", vram=0)) == "qwen3.5:4b"
    assert setup.recommended_model(facts(gpu="apple", vram=0, ram=16)) == "qwen3.5:9b"
    assert setup.recommended_model(facts(gpu="apple", vram=0, ram=8)) == "qwen3.5:4b"


def test_a_fresh_linux_gets_everything_and_a_ready_one_only_the_checks():
    fresh = setup.plan(facts(has=("apt-get", "sudo", "curl")), options())
    text = "\n".join(titles(fresh))
    assert "engine environment (chatbot_llm): created" in text and "agent environment (chatbot_agent): created" in text
    assert "git, bubblewrap (system packages)" in text and "Ollama, which runs the AI models" in text
    assert "chat model qwen3.5:9b" in text and "embedding model (memory and documents) bge-m3" in text
    assert titles(fresh)[-1] == "start CarlEgid, check that it answers, open it"
    assert [step.admin for step in fresh if "system packages" in step.title or "Ollama" in step.title] == [True, True]
    assert round(sum(step.download_gb for step in fresh), 1) == round(4.5 + 0.05 + 1.0 + 6.6 + 1.2 + 0.2, 1)

    ready = setup.plan(facts(has=("git", "bwrap", "ollama"), envs=("chatbot_llm", "chatbot_agent")),
                       options(no_start=True))
    text = "\n".join(titles(ready))
    assert "present, packages checked" in text and "Ollama" not in text and "bubblewrap" not in text
    assert sum(step.download_gb for step in ready if "environment" in step.title) == 0
    assert "start CarlEgid" not in text


def test_models_already_there_are_not_pulled_again(monkeypatch):
    monkeypatch.setattr(setup, "installed_models", lambda: {"qwen3.5:4b", "bge-m3:latest"})
    steps = setup.plan(facts(vram=4.0, has=("git", "bwrap", "ollama")), options())
    assert not [title for title in titles(steps) if "model" in title]
    assert not [t for t in titles(setup.plan(facts(), options(no_models=True))) if "chat model" in t or "bge-m3" in t]


def test_each_system_installs_its_own_way():
    mac_brew = titles(setup.plan(facts(system="Darwin", gpu="apple", vram=0, has=("brew",)), options()))
    assert "git (Homebrew)" in mac_brew and "Ollama (Homebrew)" in mac_brew
    mac_bare = titles(setup.plan(facts(system="Darwin", gpu="apple", vram=0), options()))
    assert any("Apple's command line tools" in t for t in mac_bare) and "Ollama app into ~/Applications" in mac_bare
    windows = titles(setup.plan(facts(system="Windows", has=("winget",)), options()))
    assert "git (winget)" in windows and "Ollama (winget)" in windows
    assert "CarlEgid in the Start menu" in windows
    bare = titles(setup.plan(facts(system="Windows"), options()))
    assert "Ollama (its official installer)" in bare
    assert not any("bubblewrap" in t for t in windows + mac_brew)


def test_the_owners_settings_keep_their_values():
    text = "# mine\nserver:\n  engine_port: 8780\nagent:\n  python_executable: /my/python\n"
    wanted = {"agent": {"python_executable": "/new/python"}, "ollama": {"default_model": "qwen3.5:9b"}}
    additions = setup.missing_settings(text, wanted)
    assert additions == {"ollama": {"default_model": "qwen3.5:9b"}}
    merged = setup.merged_settings(text, additions)
    assert merged.startswith("# mine\nserver:\n  engine_port: 8780\nagent:\n  python_executable: /my/python\n")
    assert merged.endswith('ollama:\n  default_model: "qwen3.5:9b"\n')
    inside = setup.merged_settings("agent:\n  other: 1\n", {"agent": {"python_executable": "/p"}})
    assert inside == 'agent:\n  python_executable: "/p"\n  other: 1\n'


def test_the_settings_step_writes_only_what_is_missing(tmp_path, monkeypatch):
    local, pointer = tmp_path / "settings.local.yaml", tmp_path / ".carlegid-python"
    monkeypatch.setattr(setup, "LOCAL_SETTINGS", local)
    monkeypatch.setattr(setup, "PYTHON_POINTER", pointer)
    monkeypatch.setattr(setup, "LOG_FILE", tmp_path / "install.log")
    setup.settings_step(facts(), "qwen3.5:9b").run()
    first = local.read_text()
    assert 'python_executable: "/c/envs/chatbot_agent/bin/python"' in first and 'default_model: "qwen3.5:9b"' in first
    assert pointer.read_text().strip() == "/c/envs/chatbot_llm/bin/python"
    local.write_text(first.replace("qwen3.5:9b", "my-model"))
    setup.settings_step(facts(), "qwen3.5:4b").run()                      # run again: the owner's choice stays
    assert "my-model" in local.read_text() and "qwen3.5:4b" not in local.read_text()


def test_one_question_and_a_dry_run_change_nothing(monkeypatch, capsys):
    ran = []
    monkeypatch.setattr(setup, "detect", lambda conda: facts(has=("git", "bwrap", "ollama")))
    monkeypatch.setattr(setup, "plan", lambda f, o: [setup.Step("one", lambda: ran.append(1), 1.0)])
    assert setup.main(["--conda", "/c/bin/conda", "--dry-run"]) == 0
    assert "CarlEgid will:" in capsys.readouterr().out and not ran
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    assert setup.main(["--conda", "/c/bin/conda"]) == 1 and not ran

    def no_answer(prompt):
        raise EOFError
    monkeypatch.setattr("builtins.input", no_answer)
    assert setup.main(["--conda", "/c/bin/conda"]) == 1 and not ran
    monkeypatch.setattr(setup, "LOG_FILE", Path("/dev/null"))
    assert setup.main(["--conda", "/c/bin/conda", "-y"]) == 0 and ran == [1]


def test_a_failed_step_stops_with_a_clear_message(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(setup, "LOG_FILE", tmp_path / "install.log")
    monkeypatch.setattr(setup, "detect", lambda conda: facts())

    def broken():
        raise subprocess.CalledProcessError(1, ["conda"])
    monkeypatch.setattr(setup, "plan", lambda f, o: [setup.Step("environments", broken)])
    assert setup.main(["--conda", "/c/bin/conda", "--yes"]) == 1
    assert "Run the installer again to retry" in capsys.readouterr().out
    assert "FAILED: environments" in (tmp_path / "install.log").read_text()


def test_the_starters_and_the_launchers():
    for script in ("install.sh", "Install CarlEgid.command"):
        assert subprocess.run(["bash", "-n", str(ROOT / script)]).returncode == 0, script
        assert (ROOT / script).stat().st_mode & 0o111, f"{script} must be executable"
    windows = (ROOT / "Install CarlEgid.cmd").read_bytes()
    assert b"\r\n" in windows and b"scripts\\install\\bootstrap.ps1" in windows
    assert (ROOT / "scripts" / "install" / "bootstrap.ps1").is_file()
    for launcher in ("start_carlegid.sh", "open_carlegid.sh", "stop_carlegid.sh"):
        assert ".carlegid-python" in (ROOT / "scripts" / "launch" / launcher).read_text()
    assert ".carlegid-python" in (ROOT / "scripts" / "launch" / "windows" / "carlegid.ps1").read_text()
    dry = subprocess.run(["bash", str(ROOT / "install.sh"), "--dry-run"], capture_output=True, text=True, timeout=120,
                         env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent-home"})
    assert dry.returncode == 0, dry.stderr
    assert "Miniforge" in dry.stdout and "CarlEgid will:" in dry.stdout


def test_a_browser_runtime_already_there_is_not_downloaded(monkeypatch, tmp_path):
    (tmp_path / "chromium-1200").mkdir()
    monkeypatch.setattr(setup, "playwright_folder", lambda system: tmp_path)
    assert not [t for t in titles(setup.plan(facts(), options())) if "browser runtime" in t]
