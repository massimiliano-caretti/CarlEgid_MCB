"""The health tools' schemas are the real contract under strict validation: the calls models make still pass, the
calls that cannot work are refused before the tool runs, and the operation catalogues match the tools' actions."""

from __future__ import annotations

import pytest

from engine.domains.everyday.health.tools import (HealthCalendarTool, HealthImportTool, HealthLabsTool,
                                                  HealthMedicinesTool, HealthRedFlagsTool, HealthTrendsTool,
                                                  HealthUnitsTool, HealthVisitTool)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_specs


def _violations(tool, arguments):
    return tool_argument_check(tool, arguments, strict=True).violations


@pytest.mark.parametrize("tool, arguments", [
    (HealthLabsTool(), {"action": "list"}),
    (HealthLabsTool(), {"action": "list", "target": "glucose"}),
    (HealthLabsTool(), {"action": "read", "path": "report.pdf", "ocr": "false"}),
    (HealthLabsTool(), {"action": "save", "date": "2023-02-01", "results": [
        {"name": "Glicemia", "value": "5,5", "unit": "mmol/L", "low": 3.9, "high": "5.6"}]}),
    (HealthImportTool(), {"path": "bp.csv", "dry_run": "true"}),
    (HealthImportTool(), {"action": "import", "path": "export.zip", "start": "2024-01-01"}),
    (HealthTrendsTool(), {}),
    (HealthTrendsTool(), {"target": "glicemia", "unit": "mg/dL", "chart": False}),
    (HealthUnitsTool(), {"value": "5.5", "from_unit": "mmol/L", "to_unit": "mg/dL", "analyte": "glucose"}),
    (HealthMedicinesTool(), {"action": "add", "name": "Norvasc", "active_ingredient": "amlodipina", "dose": "5 mg"}),
    (HealthMedicinesTool(), {"action": "interactions"}),
    (HealthMedicinesTool(), {"action": "stop", "name": "zocor"}),
    (HealthMedicinesTool(), {"action": "lookup", "query": "tachipirina"}),
    (HealthCalendarTool(), {"age_years": 52, "sex": "F"}),
    (HealthCalendarTool(), {"age_years": "52", "sex": "Female", "country": "US"}),
    (HealthRedFlagsTool(), {"readings": {"spo2": 90, "bogus": 1}}),
    (HealthRedFlagsTool(), {"text": "febbre", "readings": {"temperature": "38,5"}}),
    (HealthVisitTool(), {}),
    (HealthVisitTool(), {"reason": "controllo", "questions": "Devo ripetere gli esami?", "months": "6"}),
])
def test_calls_models_make_still_validate(tool, arguments):
    assert _violations(tool, arguments) == []


@pytest.mark.parametrize("tool, arguments, missing", [
    (HealthLabsTool(), {"action": "read"}, "path"),
    (HealthImportTool(), {"dry_run": True}, "path"),
    (HealthUnitsTool(), {"value": 5.5, "from_unit": "mmol/L"}, "to_unit"),
    (HealthMedicinesTool(), {"action": "stop"}, "name"),
    (HealthMedicinesTool(), {"action": "leaflet"}, "path"),
])
def test_calls_that_cannot_work_are_refused(tool, arguments, missing):
    problems = _violations(tool, arguments)
    assert problems and any(missing in problem for problem in problems)


def test_catalogues_and_annotations():
    for tool in (HealthLabsTool(), HealthMedicinesTool()):
        assert set(operation_specs(tool)) == set(tool.input_schema["properties"]["action"]["enum"])
        assert tool.operation_key == "action"
    for tool in (HealthUnitsTool(), HealthCalendarTool(), HealthRedFlagsTool()):
        assert tool.definition().annotations.to_mcp() == {"readOnlyHint": True, "idempotentHint": True,
                                                          "openWorldHint": False}
    for tool in (HealthLabsTool(), HealthImportTool(), HealthTrendsTool(), HealthMedicinesTool(), HealthVisitTool()):
        hints = tool.definition().annotations.to_mcp()
        assert hints["readOnlyHint"] is False and hints["destructiveHint"] is False
        assert hints["openWorldHint"] is False
        assert "online model" in tool.description         # the local-model-only refusal is stated


@pytest.mark.parametrize("tool, arguments", [            # values the code defaults or ignores
    (HealthCalendarTool(), {"age_years": 30, "horizon_years": 0, "sex": "donna"}),
    (HealthVisitTool(), {"months": 0}),
    (HealthUnitsTool(), {"value": 5.5, "from_unit": "mmol/L", "to_unit": "mg/dL", "analyte": "glucose",
                         "molar_mass": 0}),
    (HealthImportTool(), {"action": "read", "path": "bp.csv"}),
])
def test_values_the_code_falls_back_on_pass(tool, arguments):
    assert _violations(tool, arguments) == []


@pytest.mark.parametrize("tool, arguments", [             # values that give a wrong result
    (HealthCalendarTool(), {"age_years": -1}),
    (HealthVisitTool(), {"months": -6}),
    (HealthUnitsTool(), {"value": 1, "from_unit": "mg/dL", "to_unit": "mmol/L", "molar_mass": -180}),
])
def test_values_that_give_a_wrong_result_stay_refused(tool, arguments):
    assert _violations(tool, arguments)
