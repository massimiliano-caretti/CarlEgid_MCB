"""The Home Assistant tools' input schemas under strict argument validation, and their declared annotations."""

from __future__ import annotations

import pytest

from engine.domains.everyday.homeassistant.tools import (
    AGENT_TOOLS, HAControlTool, HADashboardTool, HAFilesTool, HAHistoryTool, HAStateTool, HASystemTool)
from engine.tools.framework.arguments import tool_argument_check


@pytest.mark.parametrize("tool, arguments", [
    (HAControlTool(), {"service": "climate.set_temperature", "targets": "soggiorno",
                       "data": {"temperature": 20, "hvac_mode": "heat"}}),
    (HAControlTool(), {"service": "notify.mobile_app_x", "data": {"message": "ciao"}, "return_response": "false"}),
    (HAStateTool(), {}),
    (HAStateTool(), {"names": ["front door lock"], "details": "true"}),
    (HAHistoryTool(), {"names": "boiler", "days": "7", "chart": False}),
    (HASystemTool(), {"part": "Backups"}),
    (HADashboardTool(), {"action": "get"}),
])
def test_calls_models_make_still_validate(tool, arguments):
    assert tool_argument_check(tool, arguments, strict=True).violations == []


def test_service_data_stays_free_form_and_service_is_required():
    assert tool_argument_check(HAControlTool(), {"targets": ["lamp"]}, strict=True).violations


def test_annotations_state_what_the_tools_do():
    hints = {factory.name: factory().definition().annotations for factory in (*AGENT_TOOLS, HAStateTool)}
    assert hints["ha_control"].destructive_hint is True and hints["ha_control"].open_world_hint is True
    assert hints["ha_config_write"].destructive_hint is True
    assert hints["ha_backup"].destructive_hint is True
    # these two write NEW files in the outputs folder (charts, CSV, the dashboard draft): not read-only
    assert hints["ha_history"].read_only_hint is False and hints["ha_dashboard"].read_only_hint is False
    assert HAFilesTool().definition().annotations.open_world_hint is False
    for name in ("ha_state", "ha_overview", "ha_system", "ha_template", "ha_troubleshoot", "ha_config"):
        assert hints[name].read_only_hint is True and hints[name].open_world_hint is True
