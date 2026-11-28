"""The interface server reads settings.local.yaml over settings.yaml, as the engine does (live 2026-11-06: lan_access
set there opened the engine to the network, and the page stayed on 127.0.0.1)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _server(monkeypatch, config: Path):
    monkeypatch.setenv("CARLEGID_CONFIG", str(config))
    monkeypatch.delenv("CARLEGID_LOCAL_CONFIG", raising=False)
    spec = importlib.util.spec_from_file_location("serve_interface_under_test", ROOT / "interface/serve_interface.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_local_overlay_reaches_the_interface_server(tmp_path, monkeypatch):
    (tmp_path / "settings.yaml").write_text("server:\n  lan_access: false\n  interface_port: 8781\n", encoding="utf-8")
    server = _server(monkeypatch, tmp_path / "settings.yaml")
    assert server.load_settings()["server"] == {"lan_access": False, "interface_port": 8781}
    (tmp_path / "settings.local.yaml").write_text("server:\n  lan_access: true\n", encoding="utf-8")
    assert server.load_settings()["server"] == {"lan_access": True, "interface_port": 8781}   # merged, not replaced
