"""The PhysComputeTool tool."""

from __future__ import annotations

import asyncio
from typing import Callable


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.science.chemistry.tools import _call
from engine.domains.science.physics import tool_specs
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.compute_catalogue import CATALOGUE, ComputeCatalogue

from engine.domains.science.physics.tools.common import ERRORS, _result


# --------------------------------------------------------------------------- #
# phys_compute
# --------------------------------------------------------------------------- #

def _operations() -> dict[str, Callable]:
    from engine.domains.science.chemistry import stats
    from engine.domains.science.physics import constants, experiment, simulate, theory, units

    def round_value(value: float, uncertainty: float | None = None, figures: int = 2) -> dict:
        if uncertainty is None:
            return {"value": stats.round_sig(float(value), figures)}
        return stats.round_to_uncertainty(float(value), float(uncertainty), figures)

    return {
        # constants, units
        "constants": constants.constants, "convert": units.convert, "dimensions": units.dimensions,
        "check_dimensions": units.check_expression,
        # relativity, particles, nuclear
        "lorentz": theory.lorentz, "relativistic_particle": theory.relativistic_particle,
        "two_body_decay": theory.two_body_decay, "invariant_mass": theory.invariant_mass,
        "doppler_relativistic": theory.doppler_relativistic, "schwarzschild": theory.schwarzschild,
        "photon": theory.photon, "compton": theory.compton, "decay": theory.decay,
        "binding_energy": theory.binding_energy,
        # optics
        "thin_lens": theory.thin_lens, "lensmaker": theory.lensmaker, "refraction": theory.refraction,
        "gaussian_beam": theory.gaussian_beam, "interference": theory.interference, "malus": theory.malus,
        "ray_matrices": simulate.ray_matrices, "diffraction": simulate.diffraction,
        # quantum
        "infinite_well": theory.infinite_well, "harmonic_oscillator": theory.harmonic_oscillator,
        "hydrogen_like": theory.hydrogen_like, "de_broglie": theory.de_broglie, "tunnelling": theory.tunnelling,
        "spin_precession": theory.spin_precession, "schroedinger_1d": simulate.schroedinger_1d,
        "qubits": simulate.qubits,
        # thermodynamics, statistical physics
        "ideal_gas_process": theory.ideal_gas_process, "carnot": theory.carnot, "blackbody": theory.blackbody,
        "ising_2d": simulate.ising_2d,
        # electromagnetism
        "point_charges": theory.point_charges, "circuit": theory.circuit, "magnetic_field": theory.magnetic_field,
        "capacitor": theory.capacitor, "cyclotron": theory.cyclotron,
        # waves, acoustics, plasma, biophysics, condensed matter, fluids
        "sound_speed": theory.sound_speed, "standing_waves": theory.standing_waves,
        "doppler_sound": theory.doppler_sound, "beats": theory.beats, "decibels": theory.decibels,
        "plasma": theory.plasma, "stokes_einstein": theory.stokes_einstein, "bragg": theory.bragg,
        "tight_binding": simulate.tight_binding, "reynolds": theory.reynolds,
        "stokes_settling": theory.stokes_settling,
        # gravitation, astrophysics, cosmology
        "kepler_orbit": theory.kepler_orbit, "magnitudes": theory.magnitudes, "cosmology": theory.cosmology,
        # data analysis
        "fit": experiment.fit, "compatibility": experiment.compatibility, "weighted_mean": experiment.weighted_mean,
        "chauvenet": experiment.chauvenet, "grubbs": stats.grubbs, "describe": stats.describe,
        "propagate": stats.uncertainty_budget, "round": round_value, "design": experiment.design,
    }


COMPUTE_OPERATIONS = tuple(_operations())

HINTS = tool_specs.COMPUTE_HINTS                   # hand-written argument hints (tool_specs.py)
# the operations most runs use, named in the description; every operation's arguments: operation="catalogue"
COMMON_OPERATIONS = ("constants", "convert", "photon", "decay", "thin_lens", "refraction", "ideal_gas_process",
                     "carnot", "circuit", "reynolds", "kepler_orbit", "magnitudes", "fit", "propagate")


class PhysComputeTool(DomainTool):
    name = "phys_compute"
    group = "science"
    read_only = True                    # computes only, in CarlEgid's process: no file written, nothing sent
    description = (
        "Physics numbers computed by CarlEgid's code (deterministic, in-process; CODATA constants): units and "
        "dimensional analysis, relativity and particles, nuclear decays, photons, optics, quantum mechanics, "
        "thermodynamics, electromagnetism, waves and acoustics, plasma, biophysics, condensed matter, fluids, "
        "orbits, magnitudes, cosmology; numerical models (1D Schroedinger, Ising, ray matrices, qubits, tight "
        "binding, diffraction); data analysis on given numbers (fits with error bars, compatibility, weighted "
        "mean, outliers, GUM / Monte Carlo propagation, rounding, experiment design). Use it instead of computing "
        "yourself; files: phys_analyze; charts: phys_plot; independent check: phys_check. Units are in the "
        "argument names. Common operations: " + ", ".join(COMMON_OPERATIONS) + ". Each operation's arguments: "
        "operation='catalogue' with args {operation: '<name>'}. Results carry their units and, where a second "
        "route exists, a check.")
    input_schema = {"type": "object", "properties": {
        "operation": {"type": "string", "enum": [CATALOGUE, *COMPUTE_OPERATIONS],
                      "description": "The computation ('catalogue': the arguments of one operation)"},
        "args": {"type": "object", "description": "The operation's keyword arguments (operation='catalogue')"}},
        "required": ["operation"]}
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Physics computation: {operation}", operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation == CATALOGUE:
            return ToolResult(CATALOGUE_OF.lookup(arguments.get("args") if isinstance(arguments.get("args"), dict)
                                                  else {}))
        functions = _operations()
        if operation not in functions:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(COMPUTE_OPERATIONS)}")
        args = arguments.get("args") if isinstance(arguments.get("args"), dict) else {}
        await context.status(msg("Physics: computing {operation}", operation=operation.replace("_", " ")))
        try:
            data = await asyncio.to_thread(_call, functions[operation], args)
        except ERRORS as exc:
            return ToolResult.failure(f"not computed: {exc}")
        return _result(f"phys {operation}", data)


CATALOGUE_OF = PhysComputeTool.operations = ComputeCatalogue(_operations, COMMON_OPERATIONS, HINTS)  # operations.py
