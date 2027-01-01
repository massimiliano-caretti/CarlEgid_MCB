"""
CarlEgid's VS Code extension installed / removed from the engine (engine/integrations/vscode_extension.py and
/api/integrations/vscode): the packed .vsix carries this engine's ports, the `code` command is driven as VS Code
expects, a missing VS Code is reported with a way to install it, and the route refuses an install without VS Code.
"""

from __future__ import annotations

import asyncio
import json
import zipfile
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from engine.api.routes.integrations import vscode as route
from engine.integrations import vscode_extension as vx

SETTINGS = SimpleNamespace(server=SimpleNamespace(engine_port=8780, interface_port=8781))


def test_the_package_carries_this_engines_ports_and_vs_codes_manifest(tmp_path):
    vsix = vx.pack(tmp_path / "x.vsix", vx.ports(SETTINGS))
    with zipfile.ZipFile(vsix) as archive:
        names = set(archive.namelist())
        ports = json.loads(archive.read("extension/lib/engine_ports.json"))
        manifest = archive.read("extension.vsixmanifest").decode()
    assert ports == {"engine": 8780, "interface": 8781}
    assert {"extension/package.json", "extension/lib/engine_detect.js", "[Content_Types].xml"} <= names
    assert not any(name.startswith("extension/test/") for name in names)
    assert f'Version="{vx.available_version()}"' in manifest


def _fake_code(tmp_path, listing=""):
    log = tmp_path / "calls.txt"
    fake = tmp_path / "code"
    fake.write_text('#!/usr/bin/env bash\necho "$@" >> "$CALLS"\n'
                    f'if [ "$1" = "--list-extensions" ]; then printf "{listing}"; fi\n'
                    'if [ "$1" = "--version" ]; then echo 1.144.0; fi\n')
    fake.chmod(0o755)
    return fake, log


def test_install_and_removal_drive_the_code_command(tmp_path, monkeypatch):
    fake, log = _fake_code(tmp_path, listing="other.ext@1.0\\ncarlegid.carlegid-vscode@1.0.0\\n")
    monkeypatch.setenv("CARLEGID_VSCODE_CLI", str(fake))
    monkeypatch.setenv("CALLS", str(log))
    monkeypatch.setenv("HOME", str(tmp_path))
    status = vx.install(SETTINGS)
    calls = log.read_text().splitlines()
    assert calls[0] == f"--uninstall-extension {vx.EXTENSION_ID}"
    assert calls[1].startswith("--install-extension ") and calls[1].endswith(".vsix --force")
    assert status["vscode"] and status["installed"] and status["installed_version"] == "1.0.0"
    assert status["vscode_version"] == "1.144.0" and status["ports"]["engine"] == 8780
    vx.uninstall(SETTINGS)
    assert f"--uninstall-extension {vx.EXTENSION_ID}" in log.read_text().splitlines()[-3:]


def test_no_vs_code_is_reported_with_a_way_to_install_it(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_VSCODE_CLI", "")
    monkeypatch.setenv("HOME", str(tmp_path))
    status = vx.status(SETTINGS)
    assert status["vscode"] is False and status["installed"] is False and status["cli"] == ""
    assert status["download_url"].startswith("https://code.visualstudio.com")
    with pytest.raises(HTTPException) as refused:
        asyncio.run(route.switch_extension(route.VsCodeSwitch(enabled=True), SimpleNamespace(settings=SETTINGS)))
    assert refused.value.status_code == 409
