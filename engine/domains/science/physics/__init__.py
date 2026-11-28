"""
Engine side of the Physics agent (engine/domains/science/physics/agent.py): theoretical, computational and
experimental physics, astrophysics included. The golden rule of the agent — the model never computes — is kept by
these modules, each unit-testable alone:

  constants   CODATA 2022 values with uncertainties (cited in every result)
  units       units, conversions and dimensional analysis of expressions (pint is the check, in the agent's Python)
  theory      closed-form physics (relativity, particles, nuclear, optics, quantum, thermodynamics, EM, waves,
              plasma, astrophysics, cosmology), each with an independent check where one exists
  simulate    numerical models (Schroedinger 1D, Ising Monte Carlo, ray matrices, qubits, tight binding, diffraction)
  experiment  data analysis: weighted fits with error bars, chi^2, compatibility, weighted mean, outliers, design
  signals     recordings and pictures: audio frequencies / beats / echoes, fringes, photo distances, plot digitizer,
              Tracker projects
  plots       charts with error bars and residual panels (Pillow)

The libraries of the field that live in the agent's Python (OpenCV for video tracking, h5py / igor2 / scikit-rf /
uproot for the data formats, pint / scipy / astropy for the checks) are reached through
engine/sandbox/helpers/physics_engine.py, sandboxed with the network off (run_helper below). FITS files are read by
engine/formats/scientific_files/fits.py, shared with the Astronomy agent and inspect_file.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from engine.core.service_views import SettingsView

HELPER = Path(__file__).resolve().parents[3] / "sandbox" / "helpers" / "physics_engine.py"
MARKER = "CARLEGID_PHYS_RESULT "


class PhysicsHelperError(RuntimeError):
    """The helper could not run (the message is for the model / the user)."""


def physics_settings(settings: Any):
    from engine.core.settings import PhysicsSettings

    return getattr(settings, "physics", None) or PhysicsSettings()


async def run_helper(context: Any, operation: str, args: dict, readable: list[Path] | None = None) -> dict:
    """
    One operation of the helper in the agent's Python, sandboxed (network off, only the helper, the Python
    environment and the input files readable, results written only into the chat's outputs folder). Returns the
    helper's answer {"ok", "result", "files", "notes", "error", "missing"}.
    """
    from engine.tools.code.python_session import python_prefix
    from engine.sandbox.core import EXIT_TIMEOUT, PURPOSE_SCRIPT, plan_for, run_sandboxed

    services: SettingsView = context.services
    settings = services.settings
    limit = float(physics_settings(settings).timeout_s)
    python = Path(str(settings.agent.python_executable))
    outputs = context.workspace / "outputs"
    outputs.mkdir(parents=True, exist_ok=True)
    request = {"operation": operation, "args": args, "outputs": str(outputs)}
    plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=[HELPER.parent, python_prefix(python),
                                                               *(readable or [])],
                    cwd=context.workspace, network=False, include_project=False, timeout_s=limit)
    run = await run_sandboxed(plan, [str(python), "-I", str(HELPER), json.dumps(request, ensure_ascii=False)],
                              context.workspace, limit, workspace=context.workspace, label=f"physics {operation}")
    for line in reversed(run.output.splitlines()):
        if line.startswith(MARKER):
            try:
                return json.loads(line[len(MARKER):])
            except ValueError:
                break
    if run.exit_reason == EXIT_TIMEOUT:
        raise PhysicsHelperError(f"the computation took longer than {limit:g} s (physics.timeout_s) and was stopped")
    raise PhysicsHelperError(f"the agent's Python ({python}) could not run the computation (exit {run.code}): "
                             f"{run.output.strip()[-600:]}")
