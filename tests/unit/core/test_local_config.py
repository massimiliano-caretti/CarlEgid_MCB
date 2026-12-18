"""Two-level configuration: versioned defaults (config/settings.yaml) + the local overlay of this computer."""

from __future__ import annotations

import yaml

from engine.core import settings as settings_module


def write(path, data):
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def test_local_overlay_is_merged_key_by_key(tmp_path, monkeypatch):
    monkeypatch.delenv("CARLEGID_LOCAL_CONFIG", raising=False)
    config = tmp_path / "settings.yaml"
    write(config, {"paths": {"data_dir": "data", "models_dir": "~/models"},
                   "agent": {"max_steps": 15, "assist_off": ["recap"]}})
    write(tmp_path / "settings.local.yaml", {"paths": {"models_dir": "~/my_models"}, "agent": {"assist_off": []}})
    raw = settings_module.load_raw_config(config)
    assert raw["paths"] == {"data_dir": "data", "models_dir": "~/my_models"}     # merged, the other key kept
    assert raw["agent"] == {"max_steps": 15, "assist_off": []}                     # lists are replaced, not merged


def test_without_local_file_the_defaults_are_used(tmp_path, monkeypatch):
    monkeypatch.delenv("CARLEGID_LOCAL_CONFIG", raising=False)
    config = tmp_path / "settings.yaml"
    write(config, {"paths": {"models_dir": "~/models"}})
    assert settings_module.load_raw_config(config) == {"paths": {"models_dir": "~/models"}}
    assert settings_module.load_raw_config(tmp_path / "missing.yaml") == {}


def test_environment_variable_names_another_local_file(tmp_path, monkeypatch):
    config = tmp_path / "settings.yaml"
    write(config, {"server": {"lan_access": False}})
    other = tmp_path / "elsewhere.yaml"
    write(other, {"server": {"lan_access": True}})
    monkeypatch.setenv("CARLEGID_LOCAL_CONFIG", str(other))
    assert settings_module.load_raw_config(config)["server"]["lan_access"] is True


def test_versioned_defaults_contain_no_personal_paths():
    text = (settings_module.PROJECT_ROOT / "config" / "settings.yaml").read_text(encoding="utf-8")
    assert "/home/" not in text and "miniforge3/envs/chatbot" not in text


def test_bare_executable_names_are_looked_up_on_the_path_never_in_the_project_folder(tmp_path, monkeypatch):
    """A fresh install (no local config): "python3" must run the PATH's python, not <project>/python3."""
    import shutil
    from pathlib import Path

    from engine.core.settings import PROJECT_ROOT, resolve_executable

    found = resolve_executable("python3")
    assert found != PROJECT_ROOT / "python3"
    assert found == Path(shutil.which("python3"))
    assert resolve_executable("no-such-command-xyz") == Path("no-such-command-xyz")     # left to the shell to report
    assert resolve_executable("~/envs/x/bin/python") == Path.home() / "envs/x/bin/python"
    assert resolve_executable("tools/python") == (PROJECT_ROOT / "tools/python").resolve()  # a path stays a path


def test_the_windows_store_python_stub_is_never_the_agent_python(tmp_path, monkeypatch):
    """Agent review I181: on Windows "python3" on the PATH is often %LOCALAPPDATA%\\Microsoft\\WindowsApps\\python3.exe,
    an alias that opens the Microsoft Store and runs nothing. Another Python on the PATH is taken instead, else the
    Python running CarlEgid; a Python really installed from the Store (its PythonSoftwareFoundation folder beside the
    alias) is kept; nothing changes on Linux / macOS."""
    import os
    import shutil
    import sys
    from pathlib import Path

    from engine.core.settings import config_files

    store = tmp_path / "WindowsApps"
    store.mkdir()
    for name in ("python3.exe", "python.exe"):
        (store / name).write_bytes(b"")
    real = tmp_path / "Python312"
    real.mkdir()
    (real / "python").write_text("#!/bin/sh\n", encoding="utf-8")
    (real / "python").chmod(0o755)
    which = shutil.which

    def fake_which(name, mode=os.F_OK | os.X_OK, path=None):
        if path is None and name in ("python3", "python"):
            return str(store / f"{name}.exe")
        return which(name, mode, path)

    monkeypatch.setattr(shutil, "which", fake_which)
    monkeypatch.setenv("PATH", os.pathsep.join([str(store), str(real)]))
    monkeypatch.setattr(config_files, "_windows", lambda: False)
    assert config_files.resolve_executable("python3") == store / "python3.exe"           # not Windows: as found
    monkeypatch.setattr(config_files, "_windows", lambda: True)
    assert config_files.resolve_executable("python3") == real / "python"                 # the stub skipped
    monkeypatch.setenv("PATH", str(store))
    assert config_files.resolve_executable("python3") == Path(sys.executable)             # nothing else: CarlEgid's
    (store / "PythonSoftwareFoundation.Python.3.12_qbz5n2kfra8p0").mkdir()
    assert config_files.resolve_executable("python3") == store / "python3.exe"           # a real Store Python
    assert config_files.resolve_executable("pip") == (Path(which("pip")) if which("pip") else Path("pip"))
