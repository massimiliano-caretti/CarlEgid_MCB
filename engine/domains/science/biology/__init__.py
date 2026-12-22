"""
Engine side of the Biology agent (engine/domains/science/biology/agent.py): the computations of biochemistry,
microbiology, genetics, ecology, epidemiology and the lab, the readers / writers of the field's files, and the
sandboxed helper for images, recordings and photos.

  numeric       special functions, least-squares fits, RK4 (plain Python + numpy: the engine has no SciPy)
  kinetics      Michaelis-Menten / Hill / inhibition models          growth       growth curves, generation time, CFU
  antibiogram   MIC / zone interpretation with the user's breakpoints   genetics  crosses, chi-square, HWE, maps, drift
  models        logistic, Lotka-Volterra, competition, SIR / SEIR, epidemiological measures
  diversity     alpha / beta diversity, Darwin Core Archives          buffers      Henderson-Hasselbalch recipes
  assays        standard curves (linear, 4PL), densitometry           fcs          FCS 2.0-3.1 read / gate / write
  sbml          SBML read / simulate (built-in MathML + RK4) / write  fieldfiles   Sea-Bird .cnv, RDML qPCR
  taxonomy      NCBI taxdump offline, GBIF / Catalogue of Life / OBIS online
  charts        SVG charts of the results
  run_helper    engine/sandbox/helpers/biology_engine.py in the AGENT's Python (scikit-image, Cellpose, StarDist,
                bioio, pyabf, pynwb, birdnetlib, pybioclip), in the task sandbox with the network OFF: only the input
                file, the helper and the local model caches are readable; results go to the chat's outputs folder.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from engine.domains.science.biology.numeric import BiologyError
from engine.core.service_views import SettingsView

HELPER = Path(__file__).resolve().parents[3] / "sandbox" / "helpers" / "biology_engine.py"
MARKER = "CARLEGID_BIO_RESULT "
# Folders where the optional libraries keep the models the user already has (read-only in the sandbox)
MODEL_CACHES = ("~/.cellpose", "~/.keras/models", "~/.cache/huggingface", "~/.cache/torch")


def biology_settings(settings: Any):
    from engine.core.settings import BiologySettings

    return getattr(settings, "biology", None) or BiologySettings()


def data_folder(settings: Any, configured: str, name: str) -> Path:
    """A configured folder, or <paths.data_dir>/biology/<name>."""
    if str(configured or "").strip():
        return Path(os.path.expanduser(str(configured)))
    base = getattr(getattr(settings, "paths", None), "data_dir", None) or Path("data")
    return Path(base) / "biology" / name


async def run_helper(context: Any, operation: str, path: Path, args: dict) -> dict:
    """
    One operation of the helper in the agent's Python, sandboxed and offline. Returns its answer ({"ok", "result",
    "files", "notes", "method", "error", "missing"}); BiologyError when it could not run at all.
    """
    from engine.tools.code.python_session import python_prefix
    from engine.sandbox.core import EXIT_TIMEOUT, PURPOSE_SCRIPT, plan_for, run_sandboxed

    services: SettingsView = context.services
    settings = services.settings
    python = Path(str(settings.agent.python_executable))
    outputs = context.workspace / "outputs"
    outputs.mkdir(parents=True, exist_ok=True)
    readable = [HELPER.parent, python_prefix(python), Path(path)]
    readable += [Path(os.path.expanduser(c)) for c in MODEL_CACHES if Path(os.path.expanduser(c)).exists()]
    limit = float(biology_settings(settings).timeout_s or 300)
    request = {"operation": operation, "path": str(path), "args": args, "outputs": str(outputs)}
    plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=readable, cwd=context.workspace, network=False,
                    include_project=False, timeout_s=limit)
    # CPU only (Cellpose gpu=False, StarDist's TensorFlow would map the whole card): the GPU is the chat model's even
    # where the sandbox shows its devices (profile off, limits only)
    offline = {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "MPLBACKEND": "Agg", "CUDA_VISIBLE_DEVICES": ""}
    run = await run_sandboxed(plan, [str(python), "-I", str(HELPER), json.dumps(request, ensure_ascii=False)],
                              context.workspace, limit, extra_env=offline, workspace=context.workspace,
                              label=f"biology {operation}")
    for line in reversed(run.output.splitlines()):
        if line.startswith(MARKER):
            try:
                return json.loads(line[len(MARKER):])
            except ValueError:
                break
    if run.exit_reason == EXIT_TIMEOUT:
        raise BiologyError(f"the analysis took longer than {limit:g} s (biology.timeout_s) and was stopped")
    raise BiologyError(f"the agent's Python ({python}) could not run the analysis (exit {run.code}): "
                       f"{run.output.strip()[-600:]}" + (f"\n{run.note()}" if run.note() else ""))
