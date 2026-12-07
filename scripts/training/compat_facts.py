"""
The facts of docs/MODEL_COMPATIBILITY.md, read from the code (compat_matrix.py renders them). Nothing here runs a model,
asks a GPU or the network: the tables are imported (torch-free modules only; a constant of a module that imports torch
is read from its source with ast), and the fine-tuning choices are those lora_backends.choose makes for a described
environment and accelerator, so every refusal, note and fallback below is the code's own text.

The MEASURED facts come from docs/research/2026-11-25-finetuning-backends-measured.md (its Setup table, its end-to-end
and head-to-head tables) and carlegid_kernels/registry.py; anything else is "code": supported, not measured here.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
RESEARCH = Path("docs/research/2026-11-25-finetuning-backends-measured.md")
for _path in (str(ROOT), str(HERE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

# The accelerators of a fine-tuning run (lora_hardware.VENDORS: the training Python's torch backend; "" = none)
ACCELERATORS = (("cuda", "NVIDIA (CUDA)"), ("hip", "AMD (ROCm)"), ("xpu", "Intel (XPU)"), ("mps", "Apple (MPS)"),
                ("", "CPU only"))
FULL_PACKAGES = {"torch": "2.9.0", "transformers": "4.53.0", "peft": "0.17.0", "accelerate": "1.0.0",
                 "bitsandbytes": "0.45.0", "liger_kernel": "0.6.0", "unsloth": "2025.1", "unsloth_zoo": "2025.1",
                 "triton": "3.3.0"}
MODALITIES = ("text", "vision", "audio", "embedding")


def constant(relative: str, name: str) -> Any:
    """A module-level literal of a source file, read without importing it (the module imports torch)."""
    tree = ast.parse((ROOT / relative).read_text(encoding="utf-8"))
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) \
            else []
        if any(isinstance(target, ast.Name) and target.id == name for target in targets):
            return ast.literal_eval(node.value)
    raise KeyError(f"{relative}: no {name}")


# --------------------------------------------------------------------------- #
# Fine-tuning: what lora_backends.choose does in a described environment
# --------------------------------------------------------------------------- #

class _Env:
    def __init__(self, packages: dict[str, str]):
        self.python, self.packages = None, dict(packages)

    def has(self, name: str) -> bool:
        return self.packages.get(name) is not None


def choice(backend: str, accelerator: str, packages: dict | None = None, **options) -> Any:
    from lora_backends import TrainingOptions, choose

    env = _Env(FULL_PACKAGES if packages is None else packages)
    return choose(TrainingOptions(backend=backend, **options), env, SimpleNamespace(accelerator=accelerator))


def without(*names: str) -> dict[str, str]:
    return {key: value for key, value in FULL_PACKAGES.items() if key not in names}


def qlora(accelerator: str, capability: float | None = 8.6, mac_arm: bool = True) -> bool:
    """lora_hardware.bitsandbytes_4bit for that accelerator (an Apple one described as arm64 macOS or not)."""
    import lora_hardware as hardware

    gpus = [hardware.GpuFacts("gpu", 8192, 8192, capability if accelerator == "cuda" else None)] if accelerator else []
    facts = hardware.HardwareFacts(vendor=hardware.VENDORS.get(accelerator or "cpu", "none"), gpus=gpus,
                                   backend=accelerator or "cpu")
    with mock.patch.object(hardware, "sys", SimpleNamespace(platform="darwin" if mac_arm else "linux")), \
            mock.patch.object(hardware, "platform", SimpleNamespace(machine=lambda: "arm64" if mac_arm else "x86_64")):
        return hardware.bitsandbytes_4bit(facts)


def training() -> dict[str, Any]:
    import lora_backends
    import lora_packing
    from carlegid_kernels import patch, registry
    from engine.core.settings import MlResearchSettings
    from engine.domains.science.mlresearch.training.kinds import embedding_plan, voice_plan

    return {"backends": [name for name in lora_backends.BACKENDS], "own": lora_backends.OWN,
            "licences": lora_backends.LICENCES, "unsloth_env": lora_backends.UNSLOTH_ENV,
            "packing_since": ".".join(map(str, lora_packing.PACKING_SINCE)),
            "logit_transforms": constant("scripts/training/lora_loss.py", "LOGIT_TRANSFORMS"),
            "cpu_max_params_b": constant("scripts/training/train_lora.py", "CPU_MAX_PARAMS_B"),
            "force_fallback": constant("scripts/training/carlegid_kernels/runtime.py", "FORCE_FALLBACK"),
            "kernel_families": patch.FAMILIES, "kernels": registry.KERNELS, "kernel_names": registry.NAMES,
            "not_built": registry.NOT_BUILT,
            "defaults": MlResearchSettings(), "vision_training": "LoRA / QLoRA on the language model, image-text examples (FEAT-10, lora_vision.py)",
            "encoder_types": sorted(embedding_plan.ENCODER_TYPES), "st_markers": embedding_plan.ST_MARKERS,
            "embedding_sources": embedding_plan.OLLAMA_SOURCES, "voice_engines": voice_plan.ENGINES,
            "piper": voice_plan.PIPER, "piper_checkpoints": voice_plan.CHECKPOINTS_REPO}


# --------------------------------------------------------------------------- #
# Families, the model guide, inference
# --------------------------------------------------------------------------- #

def families() -> dict[str, Any]:
    from engine.assistant.artifacts.runtime import speech_voices
    from engine.assistant.speech import clone_engines
    from engine.llm.catalogue import model_catalogue, model_families

    order = [*model_families.DETECTION_ORDER, model_families.GENERIC]
    guide: dict[str, dict[str, list]] = {family: {modality: [] for modality in MODALITIES} for family in order}
    for model in model_catalogue.CATALOGUE:
        family = model_families.detect_family(model.name)
        if model.embedding:
            guide[family]["embedding"].append(model)
            continue
        guide[family]["text"].append(model)
        if "vision" in model.capabilities:
            guide[family]["vision"].append(model)
    speech = [engine for engine in speech_voices.ENGINES if engine != speech_voices.CLONED]
    for engine in (*speech, *clone_engines.ENGINES):
        guide[model_families.detect_family(engine)]["audio"].append(engine)
    return {"order": order, "guide": guide, "generic": model_families.GENERIC, "detect": model_families.detect_family,
            "detection": model_families.DETECTION, "tool_markers": model_families.TOOL_MARKERS,
            "profiles": model_families.PROFILES, "clone_engines": clone_engines.ENGINES, "speech_engines": speech}


def inference() -> dict[str, Any]:
    from engine.core.settings import LlamaCppSettings, ModelFoldersSettings, RemoteModelsSettings
    from engine.llm.backends.llamacpp import accelerators, builds

    return {"vendor_backends": accelerators.VENDOR_BACKENDS, "vendor_labels": accelerators.VENDOR_LABELS,
            "vendor_order": accelerators.VENDOR_ORDER, "build_backends": builds.BACKENDS,
            "llamacpp": LlamaCppSettings(), "folders": ModelFoldersSettings(), "remote": RemoteModelsSettings()}


# --------------------------------------------------------------------------- #
# Measured (the research record)
# --------------------------------------------------------------------------- #

def _table_after(lines: list[str], heading: str) -> list[list[str]]:
    """The rows (cells) of the first Markdown table after the heading line that starts with `heading`."""
    start = next((index for index, line in enumerate(lines) if line.startswith(heading)), None)
    if start is None:
        raise KeyError(f"{RESEARCH}: no '{heading}'")
    rows, inside = [], False
    for line in lines[start + 1:]:
        if line.startswith("|"):
            inside = True
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if not all(re.fullmatch(r":?-+:?", cell) for cell in cells if cell):
                rows.append(cells)
        elif inside:
            break
    return rows


def measured() -> dict[str, Any]:
    from engine.llm.catalogue.model_families import detect_family

    lines = (ROOT / RESEARCH).read_text(encoding="utf-8").splitlines()
    setup = {row[0]: row[1] for row in _table_after(lines, "## Setup") if len(row) >= 2}
    end_to_end = _table_after(lines, "## End-to-end results")
    backends = []
    for row in end_to_end[1:]:
        name = re.match(r"[a-z_]*", row[0]).group(0)
        if name and name not in backends:
            backends.append(name)
    head = _table_after(lines, "### Head to head")
    base = setup["Base model"].split(",", 1)[0].strip()
    machine = setup["Machine"]
    return {"source": str(RESEARCH), "machine": machine, "accelerator": "cuda" if "NVIDIA" in machine else "",
            "base": base, "family": detect_family(base), "method": setup["Method"],
            "qlora": "QLoRA" in setup["Method"], "backends": backends, "head_to_head": head,
            "measured_on": re.search(r"Measured on (\d{4}-\d{2}-\d{2})", "\n".join(lines)).group(1)}
