"""
engine/domains/engineering/fabrication/tools/compute.py (L5.3c): every fab_compute action on a light tool context
(a temporary data folder, no engine, no model), with the machines declared in the workshop file supplying spindle
range, rigidity, power and build volume; fit and filament numbers checked against formulas computed here; the
configured currency and electricity price; the errors that become a failure text.
"""

from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core.settings import FabricationSettings
from engine.core.settings.formats import Model3DSettings
from engine.domains.engineering.fabrication import workshop
from engine.domains.engineering.fabrication.tools.compute import FabComputeTool
from engine.tools.framework.base import ToolContext


def context_for(tmp_path: Path, fabrication=None, user_id=None) -> ToolContext:
    """A tool context over temporary folders: the settings the fabrication tools read, nothing else."""
    async def emit(event):
        return None

    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path / "data", workspace_dir=tmp_path / "ws"),
                               model3d=Model3DSettings(), fabrication=fabrication or FabricationSettings(),
                               agent=SimpleNamespace(max_tool_output_chars=50_000))
    return ToolContext(conversation_id="chat1", model_name="test", services=SimpleNamespace(settings=settings),
                       emit=emit, user_id=user_id)


def declare(context: ToolContext, **machine) -> None:
    workshop.set_machine(workshop.path_for(context.services.settings.paths.data_dir, context.user_id), machine)


def run(context: ToolContext, **arguments):
    result = asyncio.run(FabComputeTool().run(arguments, context))
    return result, (json.loads(result.output) if result.ok else None)


@pytest.fixture
def context(tmp_path):
    return context_for(tmp_path)


def test_materials_and_catalogue(context):
    result, data = run(context, action="material", material="PETG")
    assert result.ok and "PETG" in json.dumps(data)
    result, catalogue = run(context, action="materials")
    assert result.ok and catalogue


def test_feeds_use_the_only_cnc_machine_declared(context):
    declare(context, name="Router", kind="cnc", rigidity="light", spindle_min_rpm=8000, spindle_max_rpm=18000,
            max_feed_mm_min=2000, spindle_power_w=300)
    declare(context, name="Prusa", kind="fdm", size_mm=[250, 210, 210])
    _, data = run(context, action="feeds_speeds", material="aluminium", tool_diameter=6, flutes=2)
    machine = data["machine"]
    assert machine["declared"] == "Router" and machine["rigidity"] == "light"
    assert machine["spindle_rpm_range"] == [8000.0, 18000.0] and machine["max_feed_mm_min"] == 2000.0
    assert 8000 <= data["spindle_rpm"] <= 18000 and data["feed_mm_min"] <= 2000
    _, plain = run(context, action="feeds_speeds", material="aluminium", tool_diameter=6, machine="Prusa",
                   rigidity="rigid")
    assert plain["machine"]["rigidity"] == "rigid" and plain["machine"]["declared"] == "Prusa"
    assert plain["machine"]["spindle_rpm_range"] == [0.0, 24000.0]          # a printer declares no spindle


def test_laser_power_from_the_argument_or_the_declared_laser(context):
    declare(context, name="Diode", kind="laser", laser_power_w=10)
    _, declared = run(context, action="laser_settings", material="plywood", thickness_mm=3)
    _, given = run(context, action="laser_settings", material="plywood", thickness_mm=3, power_w=20,
                   operation="engrave")
    assert declared["power_w"] == 10 and given["power_w"] == 20 and given["operation"] == "engrave"


def test_print_and_job_costs_with_the_configured_price_and_currency(tmp_path):
    context = context_for(tmp_path, FabricationSettings(currency="CHF", electricity_price_kwh=0.3))
    declare(context, name="Prusa", kind="fdm", power_w=120)
    _, fdm = run(context, action="print_cost", hours=2, mass_g=50, price_per_kg=20)
    # 50 g at 20 /kg = 1.00; 120 W x 2 h = 0.24 kWh at the configured 0.3 = 0.072
    assert fdm["currency"] == "CHF" and fdm["lines"] == {"material": 1.0, "energy_kwh": 0.24, "energy": 0.072}
    assert fdm["detail"]["material"] == "PLA"
    _, resin = run(context, action="print_cost", kind="resin", hours=1, volume_ml=30, price_per_l=40,
                   price_kwh=0.5)
    assert resin["detail"]["material"] == "standard" and resin["lines"]["energy"] == pytest.approx(0.06)
    _, job = run(context, action="job_cost", hours=3, material_cost=4, machine_per_hour=1.5)
    assert job["lines"]["machine_wear"] == 4.5 and job["lines"]["energy"] == pytest.approx(0.108)
    no_price = context_for(tmp_path / "other")
    _, unpriced = run(no_price, action="job_cost", hours=1, material_cost=2)
    assert unpriced["currency"] == "EUR" and unpriced["missing_values"]


def test_mesh_estimate(context):
    _, data = run(context, action="mesh_estimate", volume_mm3=20000, area_mm2=6000, infill=0.2)
    # shell 6000 mm2 x 1.2 mm = 7.2 cm3; inside 12.8 cm3 at 20 % = 2.56 cm3
    assert data["shell_cm3"] == 7.2 and data["plastic_cm3"] == pytest.approx(9.76)


def test_filament_mass_and_length_follow_the_cylinder_formula(context):
    _, mass = run(context, action="filament_mass", length_mm=1000, diameter_mm=1.75)
    expected = 1000 * math.pi * (1.75 / 2) ** 2 / 1000 * 1.24          # cm3 x g/cm3 (PLA 1.24)
    assert mass["mass_g"] == pytest.approx(expected, abs=0.01) and mass["density"] == 1.24
    _, length = run(context, action="filament_mass", mass_g=expected, material="PLA")
    assert length["length_m"] == pytest.approx(1.0, abs=0.002)


@pytest.mark.parametrize("arguments, key", [
    ({"action": "esteps", "current": 93, "measured_mm": 90}, "new_steps_per_mm"),
    ({"action": "rotation_distance", "current": 33.5, "measured_mm": 98}, None),
    ({"action": "axis_steps", "current": 80, "requested_mm": 100, "measured_mm": 99.5}, None),
    ({"action": "flow", "expected_mm": 0.45, "measured_mm": 0.48}, None),
    ({"action": "pressure_advance", "step": 0.005, "height_mm": 12}, None),
    ({"action": "tower", "start": 220, "step": -5, "count": 5, "band_height_mm": 10}, None),
    ({"action": "tower_value", "start": 220, "step": -5, "band_height_mm": 10, "height_mm": 25}, None),
    ({"action": "shrinkage", "nominal": [100, 50], "measured": [99.2, 49.7]}, None),
    ({"action": "resin_exposure", "times_s": [1.5, 2, 2.5], "passed": [False, True, True]}, None),
])
def test_calibrations(context, arguments, key):
    result, data = run(context, **arguments)
    assert result.ok, result.output
    if key:
        assert data[key] == pytest.approx(93 * 100 / 90, abs=0.01)


def test_split_plan_from_the_declared_or_configured_volume(context):
    _, default = run(context, action="split_plan", size_mm=[300, 100, 100])         # 220 x 220 x 250 setting
    assert default["pieces_per_axis"] == {"X": 2, "Y": 1, "Z": 1}
    declare(context, name="Big", kind="fdm", size_mm=[350, 350, 350])
    _, declared = run(context, action="split_plan", size_mm=[300, 100, 100])
    assert declared["total_pieces"] == 1


def test_fit_clearances(context):
    _, slide = run(context, action="fit", diameter_mm=8)
    assert slide["clearance_per_side_mm"] == 0.2 and slide["hole_mm"] == 8.4 and slide["pin_if_hole_is_nominal_mm"] == 7.6
    _, press = run(context, action="fit", technology="resin", fit="press", diameter_mm=5)
    assert press["hole_mm"] == 5.04
    result, _ = run(context, action="fit")
    assert not result.ok and "diameter_mm" in result.output
    result, _ = run(context, action="fit", diameter_mm=5, fit="wobbly")
    assert not result.ok                                                 # unknown fit: a failure, no crash


def test_unknown_action_and_unreadable_workshop(context):
    result, _ = run(context, action="teleport")
    assert not result.ok and "action must be one of" in result.output
    path = workshop.path_for(context.services.settings.paths.data_dir, None)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{broken")
    result, _ = run(context, action="materials")
    assert not result.ok and "cannot be read" in result.output
