"""The AeroComputeTool tool."""

from __future__ import annotations

import asyncio
from typing import Any, Callable


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.compute_catalogue import CATALOGUE
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.framework.operation_specs import catalogue_answer, function_catalogue
from engine.domains.engineering.mechanics.main_tools import _call
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.aeronautics.tools.common import _errors, _result


# --------------------------------------------------------------------------- #
# aero_compute
# --------------------------------------------------------------------------- #

def _operations() -> dict[str, Callable]:
    from engine.domains.engineering.aeronautics import (airfoils, atmosphere, design, navigation, performance, propulsion, rotors, rules,
                                    stability, windtunnel, wings)

    return {
        # atmosphere and airspeeds
        "isa": atmosphere.isa, "altitudes": atmosphere.altitudes, "airspeed": atmosphere.airspeed,
        "reynolds": windtunnel.reynolds,
        # aerodynamics
        "naca": airfoils.naca, "thin_airfoil": airfoils.thin_airfoil, "panel": airfoils.panel,
        "planform": wings.planform, "lifting_line": wings.lifting_line, "vlm": wings.vlm,
        # design
        "constraint_diagram": design.constraint_diagram, "weight_sizing": design.weight_sizing,
        "tail_sizing": design.tail_sizing, "centre_of_gravity": design.centre_of_gravity,
        "static_margin": design.static_margin, "lift_coefficient": design.lift_coefficient_needed,
        # performance and structures
        "drag_polar": performance.drag_polar, "level_flight": performance.level_flight,
        "range_endurance": performance.range_endurance, "takeoff": performance.takeoff,
        "landing": performance.landing, "climb": performance.climb, "glide": performance.glide,
        "turn": performance.turn, "vn_diagram": performance.vn_diagram, "wing_beam": performance.wing_beam,
        # stability and control
        "longitudinal_modes": stability.longitudinal, "lateral_modes": stability.lateral,
        "modes": stability.modes, "handling_qualities": stability.handling, "pid_step": stability.pid_step,
        # propulsion
        "propeller_momentum": propulsion.propeller_momentum,
        "propeller_coefficients": propulsion.propeller_coefficients, "propeller_bemt": propulsion.propeller_bemt,
        "turbojet": propulsion.turbojet, "turbofan": propulsion.turbofan, "piston_lapse": propulsion.piston_lapse,
        "electric_motor": propulsion.electric_motor, "battery": propulsion.battery,
        # rotors and drones
        "hover": rotors.hover, "forward_flight": rotors.forward_flight, "multicopter": rotors.multicopter,
        # navigation and weather text
        "wind_triangle": navigation.wind_triangle, "crosswind": navigation.crosswind, "route": navigation.route,
        "descent": navigation.descent, "metar": navigation.decode_metar, "taf": navigation.decode_taf,
        # rules
        "drone_category": rules.drone_category, "rules_topic": rules.topic,
        # wind tunnel and tests
        "test_section": windtunnel.test_section, "corrections_2d": windtunnel.corrections_2d,
        "corrections_3d": windtunnel.corrections_3d, "analyse_polar": windtunnel.analyse_polar,
    }


COMPUTE_OPERATIONS = (
    "isa", "altitudes", "airspeed", "reynolds", "naca", "thin_airfoil", "panel", "planform", "lifting_line", "vlm",
    "constraint_diagram", "weight_sizing", "tail_sizing", "centre_of_gravity", "static_margin", "lift_coefficient",
    "drag_polar", "level_flight", "range_endurance", "takeoff", "landing", "climb", "glide", "turn", "vn_diagram",
    "wing_beam", "longitudinal_modes", "lateral_modes", "modes", "handling_qualities", "pid_step",
    "propeller_momentum", "propeller_coefficients", "propeller_bemt", "turbojet", "turbofan", "piston_lapse",
    "electric_motor", "battery", "hover", "forward_flight", "multicopter", "wind_triangle", "crosswind", "route",
    "descent", "metar", "taf", "drone_category", "rules_topic", "test_section", "corrections_2d", "corrections_3d",
    "analyse_polar",
)


def _compute(operation: str, args: dict) -> tuple[Any, list[str]]:
    from engine.domains.engineering.mechanics import units

    with units.recording() as inputs:
        data = _call(_operations()[operation], args)
    return data, list(inputs)


class AeroComputeTool(DomainTool):
    name = "aero_compute"
    group = "science"
    read_only = True                    # computes only, in CarlEgid's process: no file written, nothing sent
    description = (
        "Aeronautics numbers computed by CarlEgid's code (deterministic, numpy in-process): ISA atmosphere and "
        "airspeeds, airfoils (NACA, thin airfoil theory, inviscid panel method), wings (lifting line, vortex "
        "lattice), conceptual design and sizing, performance (polar, level flight, range, take-off, landing, climb, "
        "glide, turn, V-n), stability modes and handling qualities, PID, propellers (momentum, BEMT), gas turbines, "
        "piston lapse, electric motors and batteries, rotors and multicopters, navigation (wind triangle, "
        "crosswind, route, descent), METAR / TAF decoding, drone rules with sources, wind-tunnel corrections and "
        "polars. These are textbook models: approximations within their stated assumptions. Use it instead of "
        "estimating; charts: aero_plot; XFOIL / AVL / JSBSim: aero_run. Quantities with units ('1100 kg', '120 kt', "
        "'3000 ft'); a bare number is SI and reported as assumed; angles in degrees where the name says _deg. Each "
        "operation's arguments: operation='catalogue' with args {operation: '<name>'}. Writes nothing.")
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": [CATALOGUE, *COMPUTE_OPERATIONS],
                      "description": "The computation ('catalogue': the arguments of one operation)"},
        "args": {"type": "object", "description": "The operation's keyword arguments (operation='catalogue')"}},
        "required": ["operation"]}
    operations = function_catalogue(_operations)
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Aeronautics computation: {operation}", operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation == CATALOGUE:
            return ToolResult(catalogue_answer(self, arguments.get("args")))
        if operation not in COMPUTE_OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(COMPUTE_OPERATIONS)}")
        args = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
        await context.status(msg("Aeronautics: computing {operation}", operation=operation.replace("_", " ")))
        try:
            data, inputs = await asyncio.to_thread(_compute, operation, dict(args))
        except _errors() as exc:
            return ToolResult.failure(f"not computed: {exc}")
        return _result(f"aeronautics {operation}", data, inputs)
