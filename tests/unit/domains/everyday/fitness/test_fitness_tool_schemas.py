"""The fitness tools' input schemas and operation catalogues under strict argument validation (tool_schemas.py)."""

from __future__ import annotations

import pytest

from engine.domains.everyday.fitness.tools import (
    FitnessCalcTool, FitnessEnduranceTool, FitnessExercisesTool, FitnessFoodTool, FitnessLogTool,
    FitnessProgrammeTool, FitnessReadExportTool, FitnessReadinessTool, FitnessTechniqueTool)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_help, operation_specs


def _violations(tool, arguments):
    return tool_argument_check(tool, arguments, strict=True).violations


@pytest.mark.parametrize("tool, arguments", [
    (FitnessCalcTool(), {"kind": "one_rm", "weight": 100, "reps": 5}),
    (FitnessCalcTool(), {"kind": "one_rm", "weight": "100", "reps": "5", "rir": 2, "formula": "epley"}),
    (FitnessCalcTool(), {"kind": "rpe_load", "e1rm": 150, "reps": 5, "rir": 2}),
    (FitnessCalcTool(), {"kind": "points", "total_kg": 700, "bodyweight_kg": 100, "sex": "Male"}),
    (FitnessCalcTool(), {"kind": "energy", "weight_kg": 80, "height_cm": 180, "age": 30, "sex": "male",
                         "activity": "moderate", "goal": "cut", "meals": 4}),
    (FitnessCalcTool(), {"kind": "energy", "weight_kg": 80, "body_fat_percent": 18}),
    (FitnessCalcTool(), {"kind": "body_fat_skinfolds", "sex": "male", "age": 30,
                         "skinfolds_mm": {"chest": 10, "abdomen": 20, "thigh": 15}}),
    (FitnessCalcTool(), {"kind": "hr_zones", "age": 40, "resting_hr": 55}),
    (FitnessCalcTool(), {"kind": "acwr", "sessions": [{"date": "2026-09-01", "minutes": 60, "rpe": 7}]}),
    (FitnessCalcTool(), {"kind": "acwr", "source": "garmin"}),
    (FitnessExercisesTool(), {"muscle": "chest", "equipment": "dumbbell", "limit": "5"}),
    (FitnessProgrammeTool(), {}),
    (FitnessProgrammeTool(), {"goal": "strength", "level": "intermediate", "days": 4, "export": ["xlsx", "ics"],
                              "weekdays": [0, 1, 3, 4], "hour": 7}),
    (FitnessReadExportTool(), {"path": "strong.csv", "unit": "lb", "exercises": "Squat", "chart": "false"}),
    (FitnessLogTool(), {"action": "clients"}),
    (FitnessLogTool(), {"action": "add_sets", "sets": [{"exercise": "Squat", "weight_kg": 100, "reps": 5}]}),
    (FitnessLogTool(), {"action": "add_body", "measurement": {"weight_kg": 80, "hip_cm": 95}, "client": "Anna",
                        "client_consent": True}),
    (FitnessLogTool(), {"action": "analyse", "target_reps": 3, "target_rpe": 8.5}),
    (FitnessTechniqueTool(), {"path": "squat.mp4", "view": "front"}),
    (FitnessFoodTool(), {"barcode": 8001505005707, "grams": 30}),
    (FitnessEnduranceTool(), {"action": "plan", "goal": "half_marathon", "level": "Intermediate", "days": 5}),
    (FitnessEnduranceTool(), {"action": "race_predict", "distance_km": 10, "time": "45:30"}),
    (FitnessEnduranceTool(), {"action": "race_predict", "distance_km": 5, "time": 25}),
    (FitnessReadinessTool(), {"rows": [{"date": "2026-09-01", "sleep_h": "7,5", "hrv_ms": 60, "resting_hr": 50}],
                              "acwr": 1.1}),
    (FitnessReadinessTool(), {"path": "days.csv"}),
])
def test_calls_models_make_still_validate(tool, arguments):
    assert _violations(tool, arguments) == []


@pytest.mark.parametrize("tool, arguments, field", [
    (FitnessCalcTool(), {"kind": "one_rm", "weight": 100}, "reps"),
    (FitnessCalcTool(), {"kind": "rpe_load", "e1rm": 150, "reps": 15, "rpe": 8}, "reps"),
    (FitnessCalcTool(), {"kind": "rpe_load", "e1rm": 150, "reps": 5, "rpe": 5}, "rpe"),
    (FitnessCalcTool(), {"kind": "points", "total_kg": 700, "bodyweight_kg": 100}, "sex"),
    (FitnessCalcTool(), {"kind": "body_fat_navy", "sex": "female", "height_cm": 165}, "neck_cm"),
    (FitnessCalcTool(), {"kind": "acwr", "loads": [{"date": "2026-09-01"}]}, "load"),
    (FitnessProgrammeTool(), {"days": 7}, "days"),
    (FitnessLogTool(), {"action": "add_sets"}, "sets"),
    (FitnessLogTool(), {"action": "import"}, "path"),
    (FitnessEnduranceTool(), {"action": "plan"}, "goal"),
    (FitnessEnduranceTool(), {"action": "race_predict", "distance_km": 10}, "time"),
    (FitnessReadExportTool(), {"path": "a.csv", "target_rpe": 11}, "target_rpe"),
])
def test_calls_the_tool_would_refuse_are_refused_before_it_runs(tool, arguments, field):
    violations = _violations(tool, arguments)
    assert violations and any(field in item for item in violations)


def test_fitness_calc_catalogue_covers_every_kind():
    tool = FitnessCalcTool()
    kinds = tool.input_schema["properties"]["kind"]["enum"]
    assert list(operation_specs(tool)) == kinds
    assert "skinfolds_mm" in operation_help(tool, "body_fat_skinfolds")
    for kind, spec in operation_specs(tool).items():
        assert set(spec.args.get("properties") or {}) <= set(tool.input_schema["properties"]), kind


def test_declared_defaults_match_the_code():
    from engine.domains.everyday.fitness import programme

    schema = FitnessProgrammeTool.input_schema["properties"]
    plan = programme.generate()
    assert (schema["goal"]["default"], schema["level"]["default"], schema["days"]["default"],
            schema["weeks"]["default"]) == (plan["goal"], plan["level"], plan["days_per_week"], plan["weeks"])
    assert FitnessProgrammeTool.input_schema.get("required") is None


@pytest.mark.parametrize("tool, arguments", [            # clamped / defaulted by the code: never refused
    (FitnessCalcTool(), {"kind": "energy", "weight_kg": 80, "height_cm": 180, "age": 30, "sex": "male",
                         "body_fat_percent": 0, "meals": -1}),
    (FitnessCalcTool(), {"kind": "body_fat_navy", "sex": "male", "height_cm": 180, "neck_cm": 38, "waist_cm": 85,
                         "hip_cm": 0}),
    (FitnessExercisesTool(), {"limit": 0}),
    (FitnessExercisesTool(), {"limit": -3}),
    (FitnessProgrammeTool(), {"days": 0, "weeks": 0}),
    (FitnessReadExportTool(), {"path": "a.csv", "target_reps": 0, "target_rpe": 0}),
    (FitnessLogTool(), {"action": "analyse", "target_reps": 20}),
    (FitnessTechniqueTool(), {"path": "v.mp4", "metres_per_height": 0}),
    (FitnessFoodTool(), {"barcode": "8001505005707", "grams": 0}),
    (FitnessEnduranceTool(), {"action": "plan", "goal": "10k", "days": 0, "weeks": 0}),
    (FitnessReadinessTool(), {"path": "days.csv", "acwr": -1}),
])
def test_values_the_code_clamps_or_defaults_pass(tool, arguments):
    assert _violations(tool, arguments) == []


@pytest.mark.parametrize("tool, arguments, field", [     # really rejected by the code
    (FitnessProgrammeTool(), {"weeks": 60}, "weeks"),
    (FitnessEnduranceTool(), {"action": "plan", "goal": "10k", "days": 2}, "days"),
    (FitnessEnduranceTool(), {"action": "plan", "goal": "10k", "weeks": 3}, "weeks"),
    (FitnessLogTool(), {"action": "analyse", "target_rpe": 5}, "target_rpe"),
    (FitnessCalcTool(), {"kind": "hr_zones", "age": 40, "resting_hr": 10}, "resting_hr"),
    (FitnessFoodTool(), {"barcode": "8001505005707", "grams": -5}, "grams"),
])
def test_values_the_code_rejects_stay_refused(tool, arguments, field):
    violations = _violations(tool, arguments)
    assert violations and any(field in item for item in violations)
