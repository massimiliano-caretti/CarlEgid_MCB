"""
TEST-PORT-1: the suite's settings are the versioned config/settings.yaml and nothing of this machine.

tests/conftest.py builds the session's (and every test's) configuration with no local overlay: neither this machine's
config/settings.local.yaml nor a file a shell names in CARLEGID_LOCAL_CONFIG. Until 2026-12-19 it merged the overlay
and restored about 25 keys by hand; six values still leaked into every test on the owner's machine only
(agent.specialists.coder.model, auth.password_hash_upgrade, lab.idle_runs, lab.idle_window,
bioinformatics.boltz_executable, mlresearch.python).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
import yaml

from engine.core.settings.config_files import load_raw_config, local_config_path
from tests import conftest

# TEST-PORT-1: a core test never skips (scripts/ci/verify.py fails the suite stage when one does)
pytestmark = pytest.mark.core
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# The values the tests set on purpose over the versioned ones (each one explained in tests/conftest.py). Any other
# difference from the overlay-free settings.yaml is a leak
TEST_VALUES = {
    "server.registration_invites", "server.account_required", "server.local_owner_proof", "agent.domain_agents",
    "agent.apply_model", "ollama.latest_note_only", "ollama.base_url", "comfyui.base_url", "paths.data_dir",
    "residency.warm_up_default_model", "performance.warm_turn_path", "performance.gc_freeze",
    "integrations.mcp_web.enabled", "location.lookup",
}
# One leaked value of each kind seen on 2026-12-19, plus whole sections an overlay may add
LEAKS = {
    "agent": {"specialists": {"coder": {"model": "leaked-coder:1b"}}},
    "auth": {"password_hash_upgrade": "leaked"},
    "lab": {"idle_runs": 987, "idle_window": "01:00-02:00"},
    "bioinformatics": {"boltz_executable": "~/leaked/boltz"},
    "mlresearch": {"python": "~/leaked/python"},
    "router": {"agent_model": "leaked:7b"},
    "leaked_section": {"value": 1},
}


def _flat(value, prefix: str = "") -> dict[str, object]:
    if isinstance(value, dict) and value:
        out: dict[str, object] = {}
        for key, item in value.items():
            out.update(_flat(item, f"{prefix}.{key}" if prefix else str(key)))
        return out
    return {prefix: value}


def _template_config() -> dict:
    text, _folders = conftest._isolated_config_template()
    return yaml.safe_load(text)


def _home_free(value):
    """The versioned config as the template writes it: every "~/..." path is a placeholder of the fake home."""
    if isinstance(value, dict):
        return {key: _home_free(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_home_free(item) for item in value]
    if isinstance(value, str) and (value == "~" or value.startswith("~/")):
        return "PLACEHOLDER"
    return value


def _normal(flat: dict[str, object]) -> dict[str, object]:
    return {key: re.sub(rf"{conftest.PLACEHOLDER}\d+", "PLACEHOLDER", item) if isinstance(item, str) else item
            for key, item in flat.items()}


def test_the_suite_never_reads_a_local_overlay():
    overlay = Path(os.environ["CARLEGID_LOCAL_CONFIG"])
    assert overlay == conftest.NO_LOCAL_OVERLAY and not overlay.exists()
    session = Path(os.environ["CARLEGID_CONFIG"])
    assert local_config_path(session) == overlay
    assert load_raw_config(session) == yaml.safe_load(session.read_text(encoding="utf-8"))


def test_the_test_config_is_the_versioned_one_with_only_the_documented_test_values(monkeypatch):
    monkeypatch.setenv("CARLEGID_LOCAL_CONFIG", str(conftest.NO_LOCAL_OVERLAY))
    versioned = _flat(_home_free(load_raw_config(PROJECT_ROOT / "config" / "settings.yaml")))
    template = _normal(_flat(_template_config()))
    differing = {key for key in set(versioned) | set(template)
                 if versioned.get(key, "<missing>") != template.get(key, "<missing>")}
    # mcp_servers is emptied: the versioned file may have none at all
    differing -= {key for key in differing if key == "mcp_servers" or key.startswith("mcp_servers.")}
    assert differing <= TEST_VALUES, sorted(differing - TEST_VALUES)


def test_an_overlay_named_by_the_shell_or_this_machine_changes_nothing(tmp_path, monkeypatch):
    cached = _template_config()
    leak = tmp_path / "settings.local.yaml"
    leak.write_text(yaml.safe_dump(LEAKS), encoding="utf-8")
    monkeypatch.setenv("CARLEGID_LOCAL_CONFIG", str(leak))
    conftest._isolated_config_template.cache_clear()
    try:
        rebuilt = _template_config()
    finally:
        conftest._isolated_config_template.cache_clear()
        monkeypatch.setenv("CARLEGID_LOCAL_CONFIG", str(conftest.NO_LOCAL_OVERLAY))
        conftest._isolated_config_template()                    # the session's template again, as before
    differing = {key for key in set(_flat(cached)) | set(_flat(rebuilt))
                 if _normal(_flat(cached)).get(key) != _normal(_flat(rebuilt)).get(key)}
    assert differing == set()
    assert "leaked_section" not in rebuilt
