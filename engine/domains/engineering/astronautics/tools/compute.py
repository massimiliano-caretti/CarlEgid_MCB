"""The SpaceComputeTool tool."""

from __future__ import annotations

import asyncio
from typing import Any, Callable


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.compute_catalogue import CATALOGUE
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.framework.operation_specs import catalogue_answer, function_catalogue
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.engineering.mechanics.main_tools import _call

from engine.domains.engineering.astronautics.tools.common import _errors, _result


def _operations() -> dict[str, Callable]:
    from engine.domains.engineering.astronautics import bodies, interplanetary, orbits, rockets, spacecraft
    from engine.domains.engineering.mechanics import units

    return {
        "convert": units.convert, "body": bodies.body_constants,
        # orbits
        "orbit": orbits.orbit, "state_from_elements": orbits.state_from_elements,
        "elements_from_state": orbits.elements_from_state, "kepler": orbits.kepler, "hohmann": orbits.hohmann,
        "bielliptic": orbits.bielliptic, "plane_change": orbits.plane_change, "lambert": orbits.lambert,
        "j2": orbits.j2, "sun_synchronous": orbits.sun_synchronous,
        "repeat_ground_track": orbits.repeat_ground_track, "synchronous": orbits.synchronous,
        "molniya": orbits.molniya, "eclipse": orbits.eclipse, "phasing": orbits.phasing,
        "cw_rendezvous": orbits.cw_rendezvous, "propagate": orbits.propagate, "ground_track": orbits.ground_track,
        "coverage": orbits.coverage, "walker": orbits.walker, "decay": orbits.decay,
        "station_keeping": orbits.station_keeping, "solar_pressure": orbits.solar_pressure,
        "atmosphere": _atmosphere,
        # interplanetary
        "planet_position": interplanetary.planet_position, "planets": interplanetary.planets,
        "transfer": interplanetary.transfer, "porkchop": interplanetary.porkchop, "flyby": interplanetary.flyby,
        "sphere_of_influence": interplanetary.sphere_of_influence, "escape": interplanetary.escape,
        "moon_transfer": interplanetary.moon_transfer,
        # launchers and rockets
        "rocket_equation": rockets.rocket_equation, "staging": rockets.staging,
        "optimal_staging": rockets.optimal_staging, "nozzle": rockets.nozzle, "ascent": rockets.ascent,
        "barrowman": rockets.barrowman, "model_rocket_flight": rockets.model_rocket_flight,
        # spacecraft design
        "budget": spacecraft.budget, "delta_v_budget": spacecraft.delta_v_budget,
        "link_budget": spacecraft.link_budget, "solar_array": spacecraft.solar_array, "battery": spacecraft.battery,
        "thermal_balance": spacecraft.thermal_balance, "adcs": spacecraft.adcs, "cubesat": spacecraft.cubesat,
        "life_support": spacecraft.life_support, "artificial_gravity": spacecraft.artificial_gravity,
        "reentry": spacecraft.reentry, "solar_flux": spacecraft.solar_flux,
    }


def _atmosphere(altitude: Any) -> dict:
    from engine.domains.engineering.astronautics.orbits import DRAG_NOTE, density
    from engine.domains.engineering.astronautics.quantities import qty

    h = qty(altitude, "length", "altitude")
    return {"altitude_km": h / 1e3, "density_kg_m3": density(h), "model": DRAG_NOTE.split(":")[0],
            "note": "for aircraft altitudes (below ~86 km) the ISA standard atmosphere belongs to the Aeronautics "
                    "agent"}


COMPUTE_OPERATIONS = (
    "convert", "body", "orbit", "state_from_elements", "elements_from_state", "kepler", "hohmann", "bielliptic",
    "plane_change", "lambert", "j2", "sun_synchronous", "repeat_ground_track", "synchronous", "molniya", "eclipse",
    "phasing", "cw_rendezvous", "propagate", "ground_track", "coverage", "walker", "decay", "station_keeping",
    "solar_pressure", "atmosphere", "planet_position", "planets", "transfer", "porkchop", "flyby",
    "sphere_of_influence", "escape", "moon_transfer", "rocket_equation", "staging", "optimal_staging", "nozzle",
    "ascent", "barrowman", "model_rocket_flight", "budget", "delta_v_budget", "link_budget", "solar_array",
    "battery", "thermal_balance", "adcs", "cubesat", "life_support", "artificial_gravity", "reentry", "solar_flux",
)


def _compute(operation: str, args: dict) -> tuple[Any, list[str]]:
    from engine.domains.engineering.mechanics import units

    with units.recording() as inputs:
        data = _call(_operations()[operation], args)
    return data, list(inputs)


class SpaceComputeTool(DomainTool):
    name = "space_compute"
    group = "science"
    read_only = True                    # computes only, in CarlEgid's process: no file written, nothing sent
    description = (
        "Astronautics numbers computed by CarlEgid's code (deterministic, numpy in-process, offline): orbits and "
        "transfers, Lambert, J2 / sun-synchronous / repeat ground tracks, eclipses, rendezvous (CW), propagation "
        "and ground tracks, coverage, constellations, drag lifetime (static mean atmosphere: order of magnitude), "
        "interplanetary transfers and porkchops, flybys, rocket equation and staging, nozzles, ascent, amateur "
        "rocketry (Barrowman), budgets with margins, link budget, power, thermal, ADCS, CubeSats, life support, "
        "artificial gravity, re-entry. Design-study models, not flight-qualified analyses. Use it instead of "
        "estimating; charts: space_plot; files: space_write. Quantities with units ('400 km', '7.8 km/s', '51.6 "
        "deg'); bare numbers mean km, km/s, degrees, s, kg, N, W (CW: m, m/s; barrowman / model_rocket_flight "
        "dimensions: mm). Altitudes above the body's surface; dates ISO 8601 UTC. Orbits by elements or tle text. "
        "Each operation's arguments: operation='catalogue' with args {operation: '<name>'}. Writes nothing.")
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": [CATALOGUE, *COMPUTE_OPERATIONS],
                      "description": "The computation ('catalogue': the arguments of one operation)"},
        "args": {"type": "object", "description": "The operation's keyword arguments (operation='catalogue')"}},
        "required": ["operation"]}
    operations = function_catalogue(_operations)
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Astronautics computation: {operation}", operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation == CATALOGUE:
            return ToolResult(catalogue_answer(self, arguments.get("args")))
        if operation not in COMPUTE_OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(COMPUTE_OPERATIONS)}")
        args = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
        await context.status(msg("Astronautics: computing {operation}", operation=operation.replace("_", " ")))
        try:
            data, inputs = await asyncio.to_thread(_compute, operation, dict(args))
        except _errors() as exc:
            return ToolResult.failure(f"not computed: {exc}")
        return _result(f"astronautics {operation}", data, inputs)
