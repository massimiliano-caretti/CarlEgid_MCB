"""The astronomy tools' schemas are their real contract under strict validation (catalogues: tool_specs.py)."""

from __future__ import annotations

import asyncio

from engine.domains.science.astronomy.tools import (
    AstroComputeTool, AstroExportTool, AstroSatellitePassesTool, AstroSkyTodayTool, AstroSmallBodyTool,
    AstroTidesTool)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_specs


def violations(tool, arguments):
    return tool_argument_check(tool, arguments, True).violations


def test_every_operation_has_a_catalogue_entry():
    for tool in (AstroComputeTool(), AstroExportTool()):
        specs = operation_specs(tool)
        assert set(specs) == set(tool.input_schema["properties"]["operation"]["enum"]), tool.name
        assert set(specs) == {"catalogue", *tool.OPERATIONS}, tool.name
        assert all(spec.summary for spec in specs.values()), tool.name


def test_calls_that_work_pass_and_wrong_ones_are_refused():
    compute, export = AstroComputeTool(), AstroExportTool()
    assert violations(compute, {"operation": "easter", "args": {"year": 2027}}) == []
    assert violations(compute, {"operation": "tonight", "args": {"date": "2026-10-10"}, "latitude": 45.46,
                                "longitude": 9.19, "timezone": "Europe/Rome"}) == []
    assert violations(compute, {"operation": "eclipses", "args": {"start": "2027-01-01", "kinds": "solar"}}) == []
    assert violations(compute, {"operation": "coordinates", "args": {"frame": "Galactic", "lon": 10, "lat": 5}}) == []
    assert violations(compute, {"operation": "sundial", "args": {"kind": "vertical", "wall_azimuth": 170}}) == []
    assert violations(compute, {"operation": "small_body", "args": {"mpc_line": "x" * 120, "days": 5}}) == []
    assert violations(compute, {"operation": "stars_in_field", "args": {"ra": 10}})            # dec missing
    assert violations(compute, {"operation": "sundial", "args": {"kind": "conical"}})
    assert violations(compute, {"operation": "sun", "latitude": 95, "longitude": 9})           # out of range
    assert violations(export, {"operation": "sundial_drawing", "args": {"kind": "horizontal"}}) == []
    assert violations(export, {"operation": "sky_chart", "args": {"format": "PNG", "magnitude_limit": 5}}) == []
    assert violations(export, {"operation": "calendar_ics", "args": {"source": "moon_phases", "days": 60}}) == []
    assert violations(export, {"operation": "calendar_ics", "args": {"source": "satellite_passes"}})
    assert violations(export, {"operation": "tide_chart", "args": {"hours": 24}})              # constituents


def test_the_flat_tools_accept_the_calls_models_make():
    assert violations(AstroSatellitePassesTool(), {}) == []
    assert violations(AstroSatellitePassesTool(), {"satellite": 25544, "days": 2, "visible_only": True}) == []
    assert violations(AstroSmallBodyTool(), {"object": "12P", "days": 10, "step_hours": 12}) == []
    assert violations(AstroSmallBodyTool(), {"elements": {"e": 0.2, "q": 2.1, "i": 10, "node": 80, "peri": 70,
                                                          "tp": 2461000.5, "H": 3.3}}) == []
    assert violations(AstroSmallBodyTool(), {"elements": {"q": 2.1}})                          # e, i, node, peri
    assert violations(AstroTidesTool(), {"noaa_station": 9414290, "hours": 24}) == []
    assert violations(AstroTidesTool(), {"constituents": [{"name": "M2", "amplitude": 0.5, "phase": 120}]}) == []
    assert violations(AstroTidesTool(), {"constituents": [{"name": "M2"}]})                    # amplitude
    assert violations(AstroSkyTodayTool(), {"date": "2026-10-14"}) == []


def test_values_the_helper_clamps_or_falls_back_on_pass():
    compute, export = AstroComputeTool(), AstroExportTool()
    assert violations(export, {"operation": "sky_chart", "args": {"format": ".PNG"}}) == []          # dot stripped
    assert violations(export, {"operation": "sky_animation", "args": {"format": "webm"}}) == []      # gives gif
    assert violations(compute, {"operation": "sundial", "args": {"hours": [6.5, 18, 20]}}) == []     # int(), extras
    assert violations(compute, {"operation": "sundial", "args": {"hours": [6]}})                     # IndexError
    assert violations(compute, {"operation": "small_body", "args": {"elements": {
        "e": 0.1, "q": 2, "i": 1, "node": 2, "peri": 3, "tp": 2461000.5, "kind": "minor planet"}}}) == []
    assert violations(AstroSatellitePassesTool(), {"days": 30, "min_altitude": 0}) == []          # clamped / or 10
    assert violations(AstroTidesTool(), {"noaa_station": "9414290", "hours": 5000}) == []         # clamped to 1488


def test_the_catalogue_operation_answers_without_computing():
    class Context:
        services = None

    answer = asyncio.run(AstroComputeTool().run({"operation": "catalogue", "args": {"operation": "sundial"}},
                                                Context()))
    assert answer.ok and "wall_azimuth" in answer.output
    listing = asyncio.run(AstroExportTool().run({"operation": "catalogue"}, Context()))
    assert listing.ok and "eclipse_path" in listing.output
