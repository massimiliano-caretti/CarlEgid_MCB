"""
Reproducibility report attached to every result: environment, versions, seeds and determinism flags — read, never
guessed.

  environment   the training Python (its packages read from the environment's site-packages metadata with
                importlib.metadata: nothing is imported or run), the OS, CPU count, RAM, the GPUs and the driver
                (nvidia-smi)
  git           commit, branch and whether the working tree had uncommitted changes (a dirty run cannot be
                reproduced from the commit alone)
  determinism   a static scan of the training script: seeds set for random / numpy / torch / CUDA, deterministic
                algorithms, cuDNN benchmark off, DataLoader worker seeding; the environment variables a deterministic
                CUDA run needs (CUBLAS_WORKSPACE_CONFIG, PYTHONHASHSEED); what is missing is listed
"""

from __future__ import annotations

import glob
import os
import platform
import re
import subprocess
from importlib import metadata
from pathlib import Path

KEY_PACKAGES = ("torch", "torchvision", "torchaudio", "transformers", "peft", "accelerate", "datasets", "bitsandbytes",
                "safetensors", "numpy", "scipy", "scikit-learn", "jax", "flax", "tensorflow", "lightning",
                "pytorch-lightning", "mlflow", "tensorboard", "wandb", "deepspeed", "xformers", "flash-attn",
                "triton", "onnx", "onnxruntime", "timm", "einops", "torch-geometric", "statsmodels", "pandas",
                "pyarrow", "fvcore", "torchinfo")
DETERMINISM_CHECKS = (
    ("python random seeded", r"\brandom\.seed\s*\("),
    ("numpy seeded", r"\bnp\.random\.seed\s*\(|\bnumpy\.random\.seed\s*\(|default_rng\s*\(\s*[\w.]+"),
    ("torch seeded", r"\btorch\.manual_seed\s*\(|\bseed_everything\s*\(|\bset_seed\s*\("),
    ("CUDA seeded", r"\btorch\.cuda\.manual_seed(_all)?\s*\(|\bseed_everything\s*\(|\bset_seed\s*\(|"
                    r"\btorch\.manual_seed\s*\("),
    ("deterministic algorithms", r"use_deterministic_algorithms\s*\(\s*True|deterministic\s*=\s*True"),
    ("cuDNN benchmark off", r"cudnn\.benchmark\s*=\s*False|benchmark\s*=\s*False"),
    ("DataLoader workers seeded", r"worker_init_fn\s*=|generator\s*=\s*\w"),
)


def site_packages(python: str | Path) -> list[Path]:
    exe = Path(python)
    prefix = exe.resolve().parent.parent if exe.exists() else exe.parent.parent
    found = [Path(p) for p in glob.glob(str(prefix / "lib" / "python3*" / "site-packages"))]
    windows = exe.parent / "Lib" / "site-packages"
    if windows.is_dir():
        found.append(windows)
    return found


def package_versions(python: str | Path, names: tuple[str, ...] = KEY_PACKAGES) -> dict[str, str]:
    """Installed versions of the key packages in that interpreter's environment (metadata only, nothing imported)."""
    wanted = {n.lower().replace("_", "-") for n in names}
    found: dict[str, str] = {}
    paths = [str(p) for p in site_packages(python)]
    if not paths:
        return found
    for dist in metadata.distributions(path=paths):
        name = (dist.metadata.get("Name") or "").lower().replace("_", "-")
        if name in wanted and name not in found:
            found[name] = dist.version
    return dict(sorted(found.items()))


def _run(argv: list[str], cwd: Path | None = None) -> str | None:
    from engine.core.platform import processes

    try:
        result = processes.run(argv, cwd=str(cwd) if cwd else None, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def git_state(folder: Path) -> dict:
    commit = _run(["git", "-C", str(folder), "rev-parse", "HEAD"])
    if not commit:
        return {"git": "not a git repository (the code version cannot be recorded: commit it first)"}
    status = _run(["git", "-C", str(folder), "status", "--porcelain", "--untracked-files=no"]) or ""
    branch = _run(["git", "-C", str(folder), "rev-parse", "--abbrev-ref", "HEAD"]) or ""
    return {"commit": commit, "branch": branch, "dirty": bool(status.strip()),
            "changed_files": [line[3:] for line in status.splitlines()][:30]}


def gpus() -> list[dict]:
    from engine.core.platform.os_support import nvidia_smi

    output = _run([nvidia_smi(), "--query-gpu=name,driver_version,memory.total,compute_cap",
                   "--format=csv,noheader,nounits"])
    cards = []
    for line in (output or "").splitlines():
        cells = [c.strip() for c in line.split(",")]
        if len(cells) >= 3:
            cards.append({"name": cells[0], "driver": cells[1], "memory_mb": cells[2],
                          **({"compute_capability": cells[3]} if len(cells) > 3 else {})})
    return cards


def determinism(script: str) -> dict:
    """Static scan of a training script's source."""
    found = {label: bool(re.search(pattern, script)) for label, pattern in DETERMINISM_CHECKS}
    missing = [label for label, ok in found.items() if not ok]
    return {"checks": found, "missing": missing,
            "env_needed": {"CUBLAS_WORKSPACE_CONFIG": ":4096:8", "PYTHONHASHSEED": "<the seed>"},
            "note": ("deterministic CUDA runs also need CUBLAS_WORKSPACE_CONFIG=:4096:8 and may be slower; some "
                     "operations have no deterministic implementation (torch raises an error naming them)")}


def report(python: str | Path, project: Path | None = None, script: Path | None = None, seeds: list[int] | None = None,
           env: dict[str, str] | None = None) -> dict:
    from engine.llm.residency.gpu_memory import query_ram_memory

    result: dict = {
        "python": str(python), "packages": package_versions(python),
        "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "cpu_count": os.cpu_count(), "ram_mb": query_ram_memory().get("total_mb"), "gpus": gpus(),
    }
    if project is not None:
        result["git"] = git_state(project)
    if seeds:
        result["seeds"] = list(seeds)
    if script is not None and script.is_file():
        result["determinism"] = determinism(script.read_text(encoding="utf-8", errors="replace"))
    if env:
        result["environment_variables"] = {k: v for k, v in env.items()
                                           if k in ("CUBLAS_WORKSPACE_CONFIG", "PYTHONHASHSEED", "CUDA_VISIBLE_DEVICES",
                                                    "HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE")}
    return result
