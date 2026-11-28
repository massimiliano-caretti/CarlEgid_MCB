"""
The agriculture tools' schemas are the contract strict validation enforces: the calls the agent makes (and the
existing tests make) validate; calls the code cannot run are refused with the operation's expected shape.
"""

from __future__ import annotations

import pytest

from engine.domains.everyday.agriculture.tools import (AgriComputeTool, AgriGardenTool, AgriIdentifyTool,
                                                       AgriPlantNetTool, AgriRecordsTool, AgriSentinelTool,
                                                       AgriStationTool, AgriWeatherTool)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_specs


def check(tool, arguments):
    return tool_argument_check(tool, arguments, strict=True)


def test_every_compute_operation_has_a_spec_and_the_enum_matches():
    tool = AgriComputeTool()
    specs = operation_specs(tool)
    assert tuple(specs) == AgriComputeTool.OPERATIONS
    assert tool.definition().input_schema["properties"]["operation"]["enum"] == list(AgriComputeTool.OPERATIONS)
    assert all(spec.summary and spec.args.get("type") == "object" for spec in specs.values())


def test_flat_catalogues_cover_their_discriminators():
    assert tuple(operation_specs(AgriWeatherTool())) == AgriWeatherTool.MODES
    assert tuple(operation_specs(AgriRecordsTool())) == AgriRecordsTool.ACTIONS
    assert set(operation_specs(AgriGardenTool())) == {"layout", "calendar"}


@pytest.mark.parametrize("arguments", [
    {"operation": "dose", "args": {"area_ha": 0.5, "dose_per_ha": 2.5, "dose_unit": "kg", "water_l_per_ha": 1000,
                                   "tank_l": 200}},
    {"operation": "et0", "args": {"tmax": 21.5, "tmin": "12,3", "latitude": 50.8, "altitude": 100,
                                  "date": "2024-07-06", "rh_max": 84, "rh_min": 63, "wind": 2.78, "wind_height": 10,
                                  "sunshine_hours": 9.25}},
    {"operation": "et0", "args": {"tmax": 30, "tmin": 20, "latitude": 13.7, "date": 105, "tmean": 30.2,
                                  "t_previous_month": 29.2}},
    {"operation": "water_balance", "args": {"days": [{"date": "2026-06-01", "et0": 5.1, "rain": 0},
                                                     {"date": "2026-06-02", "et0": None, "rain": 12}],
                                            "crop": "olivo", "kc_fixed": 0.7, "texture": "medio impasto",
                                            "irrigations": {"2026-06-01": 10}, "area_m2": 1000, "plants": 40}},
    {"operation": "gdd", "args": {"rows": [{"date": "2026-04-01", "tmax": 20, "tmin": 8}], "preset": "Grapevine"}},
    {"operation": "fertiliser_plan", "args": {"crop": "olivo", "yield_t_ha": 6, "soil": {
        "total_n_permille": 1.2, "organic_matter_pct": 1.8, "olsen_p2o5_ppm": 15, "k2o_ppm": 120, "texture": "loam"}}},
    {"operation": "soil_report", "path": "analisi.csv"},
    {"operation": "olive_maturity", "args": {"counts": [10, 20, 30, 20, 10, 5, 3, 2]}},
    {"operation": "bbch", "args": {"scale": "vite", "code": "81"}},
    {"operation": "pre_harvest", "args": {"phi_days": 20}},
])
def test_real_compute_calls_validate(arguments):
    result = check(AgriComputeTool(), arguments)
    assert not result.violations, result.violations


@pytest.mark.parametrize("arguments, missing", [
    ({"operation": "texture", "args": {"sand_pct": 40, "silt_pct": 40}}, "clay_pct"),
    ({"operation": "dose", "args": {"dose_per_ha": 2}}, "area_ha"),
    ({"operation": "winkler", "args": {"rows": []}}, "year"),
])
def test_compute_calls_the_code_cannot_run_are_refused_with_the_shape(arguments, missing):
    result = check(AgriComputeTool(), arguments)
    assert result.violations and missing in " ".join(result.violations)
    assert "operation=" in result.expected


def test_weather_station_and_identification_calls():
    weather = AgriWeatherTool()
    for arguments in ({"mode": "water", "latitude": 43.84, "longitude": 10.5, "crop": "olivo",
                       "texture": "sandy loam", "area_m2": 1000, "plants": 40},
                      {"mode": "gdd", "place": "Bologna", "start": "2026-01-01", "preset": "olive_fly"},
                      {"mode": "Spray"}, {"mode": "et0", "past_days": "3"}):
        assert not check(weather, arguments).violations, arguments
    assert check(weather, {"mode": "astrology"}).violations
    station = {"path": "export.csv", "latitude": 43.8, "units": {"temperature": "f", "wind": "mph"}}
    assert not check(AgriStationTool(), station).violations
    assert check(AgriStationTool(), {"latitude": 43.8}).violations
    assert not check(AgriIdentifyTool(), {"path": "leaf.jpg", "kind": "disease", "top_k": 3}).violations
    assert check(AgriPlantNetTool(), {"path": "leaf.jpg", "organ": "root"}).violations
    assert not check(AgriSentinelTool(), {"bbox": [10.1, 43.8, 10.2, 43.9], "max_cloud": 0}).violations


def test_registers_and_garden_calls():
    records = AgriRecordsTool()
    add = {"action": "add", "kind": "register", "entry": {"date": "2026-05-10", "type": "treatment", "crop": "vite",
                                                          "product": "Poltiglia", "dose": 2.5, "target": "peronospora",
                                                          "phi_days": 20, "operator": "Max"}}
    assert not check(records, add).violations
    assert not check(records, {"action": "list", "kind": "hives", "filters": {"hive": "A1"}}).violations
    assert not check(records, {"action": "season_report", "areas_ha": {"Vigna": 1.2}}).violations
    assert check(records, {"action": "copper_budget"}).violations
    garden = AgriGardenTool()
    beds = [{"name": "A", "width_m": 1.2, "length_m": 3,
             "rows": [{"crop": "tomato", "row_spacing_m": 0.6, "plant_spacing_m": 0.5}]}]
    assert not check(garden, {"action": "layout", "beds": beds, "title": "orto"}).violations
    assert not check(garden, {"action": "calendar", "events": [{"date": "2026-03-01", "title": "Semina"}]}).violations
    assert check(garden, {"action": "calendar"}).violations
    assert check(garden, {"action": "layout", "beds": [{"name": "B", "rows": []}]}).violations


@pytest.mark.parametrize("tool, arguments", [
    (AgriWeatherTool(), {"mode": "et0", "past_days": 200, "days": 0}),           # clamped / 0 = 7
    (AgriWeatherTool(), {"mode": "frost", "years": 99}),                          # clamped to 30
    (AgriWeatherTool(), {"mode": "water", "crop": "olivo", "stage_lengths": []}),  # empty = Table 11
    (AgriIdentifyTool(), {"path": "leaf.jpg", "top_k": 50, "kind": "pest"}),      # clamped; other kind = species
    (AgriPlantNetTool(), {"path": "leaf.jpg", "top_k": 0}),                       # 0 = the setting
    (AgriSentinelTool(), {"latitude": 43.8, "longitude": 10.5, "top": 500, "bbox": []}),
    (AgriGardenTool(), {"action": "layout", "scale_px_per_m": 0, "beds": [{"width_m": 1, "length_m": 2}]}),
    (AgriComputeTool(), {"operation": "kc_curve", "args": {"crop": "tomato", "table_row": 9, "stage_lengths": []}}),
    (AgriComputeTool(), {"operation": "rotation", "args": {"plan": [], "gap_years": 0}}),
    (AgriComputeTool(), {"operation": "fertiliser_plan", "args": {"yield_t_ha": 5, "soil": {}, "uptake": []}}),
])
def test_values_the_code_clamps_or_defaults_are_not_refused(tool, arguments):
    assert not check(tool, arguments).violations


@pytest.mark.parametrize("tool, arguments", [
    (AgriComputeTool(), {"operation": "olive_maturity", "args": {"counts": [1] * 9}}),
    (AgriComputeTool(), {"operation": "olive_maturity", "args": {"counts": [1, 1, 1, 1, 1, 1, 1, -1]}}),
    (AgriComputeTool(), {"operation": "pre_harvest", "args": {"phi_days": -1}}),
    (AgriComputeTool(), {"operation": "germination", "args": {"sown": 0}}),
    (AgriComputeTool(), {"operation": "et0", "args": {"tmax": 20, "tmin": 10, "latitude": 45, "date": 400}}),
    (AgriComputeTool(), {"operation": "kc_curve", "args": {"crop": "tomato", "stage_lengths": [1, 2, 3, 4, 5]}}),
    (AgriSentinelTool(), {"bbox": [1, 2, 3, 4, 5]}),
    (AgriRecordsTool(), {"action": "copper_budget", "area_ha": 0}),
    (AgriGardenTool(), {"action": "layout", "beds": [{"width_m": 0, "length_m": 2}]}),
    (AgriGardenTool(), {"action": "layout", "scale_px_per_m": -5, "beds": [{"width_m": 1, "length_m": 2}]}),
    (AgriStationTool(), {"path": "export.csv", "units": {"temperature": "°F"}}),
])
def test_values_the_code_rejects_or_misreads_are_refused(tool, arguments):
    assert check(tool, arguments).violations


def test_annotations_state_the_verified_behaviour():
    hints = {tool.name: tool.definition().annotations for tool in (
        AgriComputeTool(), AgriWeatherTool(), AgriRecordsTool(), AgriGardenTool(), AgriPlantNetTool())}
    assert hints["agri_compute"].read_only_hint and hints["agri_compute"].open_world_hint is False
    assert hints["agri_weather"].open_world_hint and hints["agri_plantnet"].open_world_hint
    assert hints["agri_records"].destructive_hint is False and hints["agri_records"].read_only_hint is False
    assert hints["agri_garden"].destructive_hint is False and hints["agri_garden"].idempotent_hint is False
