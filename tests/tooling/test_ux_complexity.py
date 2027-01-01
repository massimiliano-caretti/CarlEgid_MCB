"""
UX-1: scripts/dev/ux_complexity.py measures the visible controls per features.profile on an isolated engine
(skipped without Playwright or its installed headless shell: nothing is downloaded). The page reaches no address but
its own (no live engine, no 8770-8789), and the measure finds the regions the proposal talks about.
"""

from __future__ import annotations

import importlib
import json

import pytest

from tests.support.script_folders import add_script_folders

pytest.importorskip("playwright.sync_api")
add_script_folders("dev")
ux = importlib.import_module("ux_complexity")


def test_the_forbidden_ports_cover_the_live_ones():
    assert all(port in ux.FORBIDDEN_PORTS for port in (8770, 8779, 8780, 8781, 8789))


@pytest.mark.skipif(ux.chromium() is None, reason="no Playwright headless shell installed here")
def test_the_minimal_profile_is_measured_offline(capsys):
    assert ux.main(["--profiles", "minimal", "--json"]) == 0
    [row] = json.loads(capsys.readouterr().out)
    assert "error" not in row, row.get("error")
    assert row["features"] == ["core"] and row["refused"] == []
    first, settings = row["first_screen"], row["settings"]
    assert first["controls"] > 20 and first["composer"] > 5 and first["sidebar"] > 5
    assert "Send" in first["labels"] and "Documents" not in first["labels"]       # knowledge does not run
    assert settings["controls"] > 50 and settings["sections"] > 5
    assert sum(section["controls"] for section in settings["by_section"]) <= settings["controls"]
