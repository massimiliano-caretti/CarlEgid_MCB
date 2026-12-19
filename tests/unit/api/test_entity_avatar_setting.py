"""
The Entity's living form in the top bar (F063, interface.entity_avatar): off by default for a new install, documented
in config/settings.yaml, given to the interface by GET /api/config as the default of each browser's switch; the
interface server serves the artifacts' own three.js as vendor/three.min.js (one copy in the project, never in
index.html).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import yaml

from engine.core.settings.root import InterfaceSettings
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

ROOT = Path(__file__).resolve().parents[3]


def test_off_by_default_and_documented():
    assert InterfaceSettings().entity_avatar is False
    text = (ROOT / "config" / "settings.yaml").read_text(encoding="utf-8")
    assert yaml.safe_load(text)["interface"]["entity_avatar"] is False
    line = next(line for line in text.splitlines() if line.strip().startswith("entity_avatar:"))
    assert "#" in line and "light" in line                       # its own comment says what it is


def test_config_gives_the_interface_its_default(isolated_settings):
    with _client() as owner:
        assert _ok(owner.get("/api/config"))["entity_avatar"] is False
        owner.app.state.services.settings.interface.entity_avatar = True
        assert _ok(owner.get("/api/config"))["entity_avatar"] is True


def test_the_interface_server_serves_the_vendored_three_once():
    spec = importlib.util.spec_from_file_location("serve_interface_entity", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    target = server.SHARED_VENDOR["/vendor/three.min.js"]
    from engine.assistant.artifacts.kinds import vendored

    assert target.is_file() and target.name == vendored.FILES["three"]           # the artifacts' own copy
    assert not (ROOT / "interface" / "vendor" / "three.min.js").exists()          # never a second copy
    assert "three" not in (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
