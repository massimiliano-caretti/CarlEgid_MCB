"""The Garmin tools' input schemas and operation catalogues under strict argument validation (tool_schemas.py)."""

from __future__ import annotations

import pytest

from engine.domains.everyday.garmin.tools import (
    GarminAlertsTool, GarminConnectSyncTool, GarminCorrelateTool, GarminDailyTool, GarminExportTool, GarminHealthTool,
    GarminImportTool, GarminLiveTool, GarminSendWorkoutTool, GarminTrainingTool, GarminWorkoutTool)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_specs

SPEC = {"name": "4x1km", "sport": "running", "steps": [
    {"type": "warmup", "duration": "10min", "target": "z2"},
    {"repeat": 4, "steps": [{"type": "interval", "duration": "1km", "target": "pace 4:20-4:40"},
                            {"type": "recovery", "duration": "2min", "target": {"hr": [120, 130]}}]},
    {"type": "cooldown", "duration": "lap"}]}


def _violations(tool, arguments):
    return tool_argument_check(tool, arguments, strict=True).violations


@pytest.mark.parametrize("tool, arguments", [
    (GarminDailyTool(), {}),
    (GarminAlertsTool(), {"day": "2026-09-30"}),
    (GarminConnectSyncTool(), {"days": "14", "activities": "false"}),
    (GarminConnectSyncTool(), {"start": "2026-09-01", "end": "2026-09-30"}),
    (GarminCorrelateTool(), {"a": "sleep_total_min", "b": "stress_avg", "lag": -1, "period": "2026-09"}),
    (GarminExportTool(), {"kind": "daily_csv", "metrics": "steps, resting_hr"}),
    (GarminExportTool(), {"kind": "chart", "metrics": ["steps"], "period": "last_month"}),
    (GarminExportTool(), {"kind": "route", "activity": "2026-09-12", "formats": "kml"}),
    (GarminHealthTool(), {}),
    (GarminHealthTool(), {"view": "compare", "period": "this_month", "period_b": "last_month"}),
    (GarminHealthTool(), {"view": "dashboard", "metrics": "steps,sleep_score", "chart": True}),
    (GarminImportTool(), {"source": "usb"}),
    (GarminImportTool(), {"source": "folder", "path": "~/GARMIN"}),
    (GarminLiveTool(), {"action": "start", "channel": "ble", "device": "AA:BB", "announce_cues": True}),
    (GarminLiveTool(), {}),
    (GarminSendWorkoutTool(), {"file": "outputs/workout_4x1km.fit", "via": "usb"}),
    (GarminTrainingTool(), {"view": "records", "sport": "running"}),
    (GarminTrainingTool(), {"view": "load"}),
    (GarminWorkoutTool(), {"action": "create", "spec": SPEC}),
    (GarminWorkoutTool(), {"action": "plan", "goal": "half", "weeks": 12, "sessions_per_week": "4",
                           "start": "2026-10-19", "fit_files": True}),
])
def test_calls_models_make_still_validate(tool, arguments):
    assert _violations(tool, arguments) == []


@pytest.mark.parametrize("tool, arguments, field", [
    (GarminCorrelateTool(), {"b": "steps"}, "a"),
    (GarminExportTool(), {"kind": "route"}, "activity"),
    (GarminImportTool(), {"source": "file"}, "path"),
    (GarminSendWorkoutTool(), {"file": "w.fit"}, "via"),
    (GarminTrainingTool(), {"view": "activity"}, "activity"),
    (GarminWorkoutTool(), {"action": "create"}, "spec"),
    (GarminWorkoutTool(), {"action": "create", "spec": {"name": "x"}}, "steps"),
])
def test_calls_the_tool_would_refuse_are_refused_before_it_runs(tool, arguments, field):
    violations = _violations(tool, arguments)
    assert violations and any(field in item for item in violations)


@pytest.mark.parametrize("tool", [GarminExportTool, GarminHealthTool, GarminImportTool, GarminLiveTool,
                                  GarminTrainingTool, GarminWorkoutTool])
def test_each_catalogue_matches_its_discriminator(tool):
    instance = tool()
    key = instance.operation_key
    assert list(operation_specs(instance)) == instance.input_schema["properties"][key]["enum"]
    for name, spec in operation_specs(instance).items():
        assert set(spec.args.get("properties") or {}) <= set(instance.input_schema["properties"]), name


def test_annotations_state_the_network_use():
    assert GarminConnectSyncTool().definition().annotations.open_world_hint is True
    assert GarminSendWorkoutTool().definition().annotations.open_world_hint is True
    assert GarminDailyTool().definition().annotations.open_world_hint is False
    assert GarminHealthTool().definition().annotations.read_only_hint is False      # chart=true writes a PNG


@pytest.mark.parametrize("tool, arguments", [            # clamped / defaulted by the code: never refused
    (GarminConnectSyncTool(), {"days": 0}),
    (GarminConnectSyncTool(), {"days": -4}),
    (GarminLiveTool(), {"action": "start", "channel": "ant", "minutes": 0}),
    (GarminWorkoutTool(), {"action": "plan", "weeks": 0, "sessions_per_week": 0, "base_weekly_min": 0}),
    (GarminWorkoutTool(), {"action": "plan", "weeks": 52, "sessions_per_week": 9, "base_weekly_min": -10}),
])
def test_values_the_code_clamps_or_defaults_pass(tool, arguments):
    assert _violations(tool, arguments) == []


@pytest.mark.parametrize("arguments, field", [           # really rejected by workouts.fit_steps
    ({"action": "create", "spec": {"steps": [{"repeat": 100, "steps": [{"duration": "1min"}]}]}}, "repeat"),
    ({"action": "create", "spec": {"steps": [{"duration": "10 reps", "weight_kg": 700}]}}, "weight_kg"),
])
def test_workout_values_the_code_rejects_stay_refused(arguments, field):
    violations = _violations(GarminWorkoutTool(), arguments)
    assert violations and any(field in item for item in violations)
