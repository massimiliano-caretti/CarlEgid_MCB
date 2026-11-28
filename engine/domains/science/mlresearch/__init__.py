"""
Engine side of the "AI / ML Research" agent (engine/domains/science/mlresearch/agent.py): design, train, evaluate and
compare neural networks on the user's GPU. The golden rule — every number comes from a run, a log or a computation,
never from the model — is kept by these modules, each unit-testable alone:

  stats         several seeds per configuration: mean +- CI, paired / unpaired tests, bootstrap, Holm, seeds needed
  budget        GPU memory of a training / inference run (weights, gradients, optimizer, activations, logits, KV cache)
                and the largest batch that fits the free VRAM measured by the tool
  architecture  shapes, parameters, FLOPs, activations, receptive field and sequence-length complexity of a model
                description; the exponent fitted on a small synthetic benchmark
  formats       torch-free, code-free readers: safetensors, GGUF, PyTorch zip checkpoints (restricted unpickler),
                ONNX, TensorBoard event files
  registry      the experiment registry of a project in the MLflow file-store layout (runs, comparisons, ablations,
                curves, TensorBoard / wandb imports)
  datasets      splits, records, train / validation / test leakage (exact + near duplicates), dataset cards
  licences      model / dataset licences classified before use
  repro         the reproducibility report attached to every result
  training      the safety around every fine-tuning run: supervisor, preemptible GPU lease, heat guard, caps, disk,
                resumable records and the run's measures (training/__init__.py)

The libraries of the field (PyTorch, pyarrow) live in the TRAINING Python (mlresearch.python, else the agent's
Python; another environment with PyTorch found by engine/llm/activation_steering's search is only suggested, never switched to) and are reached through
engine/sandbox/helpers/ml_engine.py (profiling, Arrow / Parquet conversion, a measured toy model), sandboxed; training
runs are background jobs of the chat (engine/domains/science/mlresearch/tools/ ml_train) that import
engine/sandbox/helpers/carlegid_ml.py to log metrics and stop early on NaN / divergence. LoRA / QLoRA fine-tuning
reuses scripts/training/train_lora.py (plan + training), and model folders are read with engine/llm/activation_steering/model_files.py.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from engine.core.service_views import SettingsView

PROJECT_ROOT = Path(__file__).resolve().parents[4]
HELPER = PROJECT_ROOT / "engine" / "sandbox" / "helpers" / "ml_engine.py"
TRACKER = PROJECT_ROOT / "engine" / "sandbox" / "helpers" / "carlegid_ml.py"
TRAIN_LORA = PROJECT_ROOT / "scripts" / "training" / "train_lora.py"
MARKER = "CARLEGID_ML_RESULT "


class MlHelperError(RuntimeError):
    """The helper could not run (the message is for the model / the user)."""


def ml_settings(settings: Any):
    from engine.core.settings import MlResearchSettings

    return getattr(settings, "mlresearch", None) or MlResearchSettings()


def training_python(settings: Any) -> str:
    """mlresearch.python, else the agent's Python (agent.python_executable: the one the dependency report checks)."""
    configured = str(getattr(ml_settings(settings), "python", "") or "")
    if configured:
        return str(Path(configured).expanduser())
    return str(getattr(settings.agent, "python_executable", "") or "python3")


def torch_elsewhere(settings: Any) -> str:
    """
    Another Python of this computer with torch + transformers (the steering worker's search, engine/llm/activation_steering), when
    the training Python is a different one: the hint "set mlresearch.python to ..." (never switched silently).
    """
    try:
        from engine.llm.activation_steering.backend import find_worker_python

        found = find_worker_python(str(getattr(getattr(settings, "steering", None), "python", "") or ""))
    except Exception:                                   # a broken steering config never blocks the agent
        return ""
    if found and Path(found).resolve() != Path(training_python(settings)).expanduser().resolve():
        return found
    return ""


def load_train_lora():
    """
    scripts/training/train_lora.py as a module (its plan functions are reused, never copied). MlHelperError when the script is
    missing or fails to load; a failed load leaves nothing cached, so the next call tries again.
    """
    import importlib.util
    import sys

    name = "carlegid_train_lora"
    if name in sys.modules:
        return sys.modules[name]
    if not TRAIN_LORA.is_file():
        raise MlHelperError(f"LoRA / QLoRA fine-tuning is not available: {TRAIN_LORA} is missing")
    spec = importlib.util.spec_from_file_location(name, TRAIN_LORA)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        sys.modules.pop(name, None)
        raise MlHelperError(f"LoRA / QLoRA fine-tuning is not available: {TRAIN_LORA.name} failed to load ({exc})") \
            from exc
    return module


async def run_helper(context: Any, operation: str, args: dict, readable: list[Path] | None = None,
                     writable: list[Path] | None = None, gpu: bool = False, cwd: Path | None = None,
                     outputs: Path | None = None) -> dict:
    """
    One operation of the helper in the training Python, sandboxed (network off, the helper, the Python environment
    and the inputs readable, results written only into the chat's outputs folder).
    """
    from engine.tools.code.python_session import python_prefix
    from engine.sandbox.core import EXIT_TIMEOUT, PURPOSE_SCRIPT, plan_for, run_sandboxed

    services: SettingsView = context.services
    settings = services.settings
    limit = float(ml_settings(settings).helper_timeout_s)
    python = Path(training_python(settings))
    outputs = outputs or context.workspace / "outputs"
    outputs.mkdir(parents=True, exist_ok=True)
    request = {"operation": operation, "args": args, "outputs": str(outputs)}
    plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=[HELPER.parent, python_prefix(python), *(readable or [])],
                    writable=[outputs, *(writable or [])], cwd=cwd or context.workspace, network=False, gpu=gpu,
                    include_project=False, timeout_s=limit)
    run = await run_sandboxed(plan, [str(python), "-I", str(HELPER), json.dumps(request, ensure_ascii=False)],
                              cwd or context.workspace, limit, workspace=context.workspace, label=f"ml {operation}")
    for line in reversed(run.output.splitlines()):
        if line.startswith(MARKER):
            try:
                return json.loads(line[len(MARKER):])
            except ValueError:
                break
    if run.exit_reason == EXIT_TIMEOUT:
        raise MlHelperError(f"the run took longer than {limit:g} s (mlresearch.helper_timeout_s) and was stopped")
    raise MlHelperError(f"the training Python ({python}) could not run it (exit {run.code}): "
                        f"{run.output.strip()[-600:]}")
