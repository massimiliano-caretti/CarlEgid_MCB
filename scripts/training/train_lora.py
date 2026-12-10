"""
Optional LoRA / QLoRA fine-tuning on CarlEgid's own successful trajectories (scripts/training/export_trajectories.py),
and the path back into Ollama. Nothing runs automatically, nothing is installed, no base model is downloaded.

1. PLAN (the default; writes nothing heavy): python scripts/training/train_lora.py --base-model ~/models/hf/<model>
   Detects the Python with PyTorch (--python, else steering.python, else the steering backend's find_worker_python),
   its transformers / peft / accelerate / bitsandbytes (on the filesystem, never imported), the hardware THROUGH that
   Python's torch (lora_hardware.py: CUDA, ROCm, Intel XPU, Apple MPS or CPU; nvidia-smi only as an extra), the base
   model folder (config.json + safetensors sizes) and the dataset, and plans: LoRA in bf16/fp16 when the model fits,
   4-bit QLoRA when only that fits, sequence length and batch size from the free VRAM, gradient accumulation to a fixed
   effective batch, the disk the run writes. When it cannot work it says why (with the install / download command).

2. TRAIN (only with --train): the plan in a run folder (data/training/lora/<name>/), supervised by
   engine/domains/science/mlresearch/training/supervisor.py (disk, heat guard, GPU lease, caps of D113, energy,
   reproducibility record), the worker (lora_worker.py) in the detected environment, Hugging Face offline. The adapter
   goes to <run>/adapter with plan.json and metrics/. The loss covers the assistant turns only, rendered with the base
   model's own chat template (tool calls learned in its native format). --resume RUN_DIR continues a run. The backend
   (--backend / mlresearch.training_backend) and its memory options are chosen by lora_backends.py into plan.json
   (lora_loss.py, lora_packing.py, lora_recompute.py, optimizer, allocator); estimates in lora_memory.py. --search
   TRIALS: a budgeted rank / learning-rate search (lora_search.py); --log-to: scalars in <run>/logs (lora_scalars.py).
   CA-6: --recipe FILE.yaml reads a LlamaFactory training recipe as the configuration (lora_recipe_yaml.py).

3. OLLAMA (--export-ollama ADAPTER_DIR [--route adapter|merged|nvfp4] [--ollama-base MODEL] [--quantize Q4_K_M]):
   lora_export.py writes the Modelfile and <run>/export/export.json and prints the commands (runs them only with
   --run); llama.cpp ($LLAMA_CPP_DIR, llamacpp.binary, llama-server on the PATH, ~/llama.cpp) is never installed.
     adapter (default)  convert_lora_to_gguf.py -> adapter.gguf; Modelfile FROM <ollama base> + ADAPTER (without
                        llama.cpp: the safetensors folder). The Ollama base must be built from the SAME weights.
     merged             lora_merge.py (CPU) -> convert_hf_to_gguf.py -> llama-quantize when asked and found (else
                        ollama create --quantize); disk and RAM estimated. nvfp4: no Ollama (nvfp4_export.py).
   Then ollama create; compare the new model with the base on the coding bench before using it. UNS-7: --checkpoint
   NAME|latest|best (--list-checkpoints RUN_DIR), --imatrix [--calibration FILE] (lora_imatrix.py). I213 E1: --quantize
   auto [--perplexity-text F] [--quant-margin M]: smallest type within M of f16's perplexity (lora_quant_choice).
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))                # the siblings below

from lora_backends import BACKENDS, OPTIONAL_PACKAGES, TrainingOptions, choose, estimate_chunked, options_of   # noqa: E402,F401
from lora_tuning import FILE_NAME as TUNING_FILE, read as read_tuning                                # noqa: E402
from lora_hardware import TORCH_DEVICE, GpuFacts, HardwareFacts, bitsandbytes_4bit, detect_hardware  # noqa: E402,F401
from lora_memory import MB, OFFLOAD_BY_BUDGET, estimate_disk_mb, estimate_mb, recompute_plan     # noqa: E402,F401
from lora_export import QUANTS, ROUTES, export_ollama, plan_export, weights_mb, write_plan           # noqa: E402,F401
from lora_checkpoints import best as best_checkpoint, format_rows, list_checkpoints                  # noqa: E402,F401
from lora_imatrix import (IMATRIX_TYPES, default_threads, find_imatrix, installed_types, model_layers,  # noqa: E402,F401
                          offload_layers)
from lora_ollama import _quote, find_converter, find_llamacpp, ollama_steps                          # noqa: E402,F401
from lora_report import format_report, measured_runs, plan_report                                    # noqa: E402,F401
from lora_worker import assistant_mask                                                       # noqa: E402,F401
from lora_data import CHARS_PER_TOKEN, DatasetFacts, dataset_facts                           # noqa: E402,F401
from trajectory_dataset import confirm_sample, sample_unread                                 # noqa: E402
import lora_ddp, lora_recipe_yaml                                                            # noqa: E401,E402

DEFAULT_DATA = PROJECT_DIR / "data" / "training" / "trajectories"
DEFAULT_OUT = PROJECT_DIR / "data" / "training" / "lora"
REQUIRED = ("torch", "transformers", "peft", "accelerate")
EFFECTIVE_BATCH = 16                # examples per optimizer step (gradient accumulation fills the rest)
SEQ_CANDIDATES = (8192, 4096, 3072, 2048, 1536, 1024, 768, 512)
BATCH_CANDIDATES = (8, 4, 2, 1)
MIN_SEQ = 512
USABLE_SHARE = 0.90                 # of the free VRAM
CPU_MAX_PARAMS_B = 1.5              # --allow-cpu: only tiny models (anything bigger takes days)


# --------------------------------------------------------------------------- #
# Facts
# --------------------------------------------------------------------------- #

@dataclass
class EnvFacts:
    python: str | None = None
    packages: dict[str, str | None] = field(default_factory=dict)     # name -> version (None = missing)

    def has(self, name: str) -> bool:
        return self.packages.get(name) is not None

    @property
    def missing(self) -> list[str]:
        return [name for name in REQUIRED if not self.has(name)]


@dataclass
class ModelFacts:
    path: str
    params_b: float
    n_layers: int
    hidden: int
    vocab: int
    context_length: int
    model_type: str = ""
    has_tools: bool = False


@dataclass
class Plan:
    ok: bool
    reason: str = ""
    method: str = ""                           # lora | qlora
    device: str = "cuda"
    dtype: str = "bf16"                        # bf16 | fp16 | fp32
    seq_len: int = 0
    batch_size: int = 0
    grad_accum: int = 0
    lora_rank: int = 16
    lora_alpha: int = 32
    epochs: int = 2
    learning_rate: float = 2e-4
    seed: int = 42
    estimated_mb: int = 0
    estimated_disk_mb: int = 0                 # checkpoints kept + adapter + merged model + GGUF
    budget_mb: int = 0
    backend: str = "carlegid"                  # carlegid | peft | liger | unsloth (lora_backends.py)
    backend_reason: str = ""
    chunked_loss: bool = False                 # the head's loss over chunks of tokens (lora_loss.py)
    packing: bool = False                      # padding-free packed rows (lora_packing.py)
    optim: str = ""                            # the HF optimizer name ("" = the Trainer's default)
    alloc_env: dict[str, str] = field(default_factory=dict)
    recompute: str = "all"                     # all | auto (selective: full_layers kept without recomputation)
    full_layers: int = 0
    offload_layers: int = 0                    # carlegid_triton: recomputed layers whose input waits in RAM
    liger: bool = False
    kernels: list[str] = field(default_factory=list)   # carlegid_triton: CarlEgid's kernels switched on
    base_dtype: str = ""                       # "compute": QLoRA without peft's fp32 copy of norms / embeddings
    compile: bool = False                      # I213 A4: decoder layers compiled, padded batches (lora_compile.py)
    eval_bf16: str = "off"                     # INF-9: auto = the last evaluation of a QLoRA run in bf16 when it fits
    techniques: dict = field(default_factory=dict)     # PC-5.1 (lora_techniques.py): {} = every one off
    install: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    world_size: int = 1                        # FEAT-17: processes in data parallel, one per GPU (lora_ddp.choose)
    devices: list[int] = field(default_factory=list)   # FEAT-17: the run's GPUs ([] = one GPU on a computer with one)


def _site_packages(python: Path) -> list[Path]:
    """A venv's own site-packages (Unsloth Studio's), the base's too when it includes them; else the resolved env's."""
    venv, prefixes = Path(os.path.abspath(python)).parent.parent, []
    if (venv / "pyvenv.cfg").is_file():
        text = (venv / "pyvenv.cfg").read_text(encoding="utf-8", errors="replace").lower()
        prefixes = [venv] + ([python.resolve().parent.parent] if python.exists() and
                             re.search(r"include-system-site-packages\s*=\s*true", text) else [])
    prefixes = prefixes or [python.resolve().parent.parent if python.exists() else python.parent.parent]
    return [Path(p) for prefix in dict.fromkeys(prefixes) for p in glob.glob(str(prefix / "lib" / "python3*" / "site-packages"))]


def package_versions(python: str, names: tuple[str, ...] = (*REQUIRED, "bitsandbytes", *OPTIONAL_PACKAGES)) -> dict[str, str | None]:
    """Installed versions in that interpreter's environment, from the *.dist-info folders (never imported)."""
    found: dict[str, str | None] = {name: None for name in names}
    for site in _site_packages(Path(python)):
        for name in names:
            if found[name] is not None:
                continue
            infos = sorted(site.glob(f"{name}-*.dist-info")) or sorted(site.glob(f"{name.replace('-', '_')}-*.dist-info"))
            if infos:
                found[name] = infos[-1].name[len(name) + 1:-len(".dist-info")]
            elif (site / name).is_dir():
                found[name] = "unknown"
    return found


def detect_env(configured: str = "") -> EnvFacts:
    """steering.python, else the environment the steering backend would pick (torch + transformers)."""
    from engine.llm.activation_steering.backend import find_worker_python
    if not configured:
        try:
            from engine.core.settings import get_settings
            configured = getattr(get_settings().steering, "python", "") or ""
        except Exception:
            configured = ""
    python = find_worker_python(configured)
    if not python:
        return EnvFacts(None, {name: None for name in (*REQUIRED, "bitsandbytes")})
    return EnvFacts(python, package_versions(python))


def read_model(path: str | Path) -> ModelFacts:
    """Base model facts from the Hugging Face folder (torch-free; ValueError when it is not a usable folder)."""
    from engine.llm.activation_steering.model_files import read_model_folder
    folder = read_model_folder(path)
    config = json.loads((Path(folder.path) / "config.json").read_text(encoding="utf-8"))
    text = {**config, **config["text_config"]} if isinstance(config.get("text_config"), dict) else config
    bytes_per_param = 4 if folder.torch_dtype in ("float32", "torch.float32") else 2
    return ModelFacts(path=folder.path, params_b=folder.weight_bytes / bytes_per_param / 1e9, n_layers=folder.n_layers,
                      hidden=folder.hidden, vocab=int(text.get("vocab_size") or 32000), has_tools=folder.has_tools,
                      context_length=folder.context_length or 4096, model_type=folder.model_type)


# --------------------------------------------------------------------------- #
# Planning (pure: facts in, plan out)
# --------------------------------------------------------------------------- #

def install_commands(env: EnvFacts, hardware: HardwareFacts, need_4bit: bool) -> list[str]:
    packages = [name for name in REQUIRED if not env.has(name)]
    if need_4bit and hardware.accelerator and not env.has("bitsandbytes"):
        packages.append("bitsandbytes")
    if not packages:
        return []
    if env.python is None:
        extra = " bitsandbytes" if hardware.accelerator else ""
        return ["conda create -n carlegid_train python=3.11 -y",
                f"conda run -n carlegid_train python -m pip install torch transformers peft accelerate{extra}",
                "then set steering.python (config/settings.local.yaml) or pass --python to that environment's python"]
    return [f"{env.python} -m pip install {' '.join(packages)}"]


def _backend(plan: Plan, options: TrainingOptions, env: EnvFacts, hardware: HardwareFacts) -> str:
    """The backend's choices into the plan (lora_backends.choose); returns its refusal ('' = usable)."""
    chosen = choose(options, env, hardware, plan.method)
    plan.__dict__.update(backend=chosen.backend, backend_reason=chosen.reason, chunked_loss=chosen.chunked_loss, eval_bf16=chosen.eval_bf16,
                         packing=chosen.packing, optim=chosen.optim, alloc_env=dict(chosen.alloc_env), compile=chosen.compile,
                         recompute=chosen.recompute, liger=chosen.liger, kernels=chosen.kernels, base_dtype=chosen.base_dtype)
    plan.notes, plan.install, plan.techniques = plan.notes + chosen.notes, plan.install + chosen.install, chosen.techniques
    return f"backend {chosen.backend}: {chosen.refusal}" if chosen.refusal else ""


def wanted_length(model: ModelFacts, data: DatasetFacts, max_seq: int = 0) -> int:
    """The tokens per example the plan tries to keep: the data's p95, capped by max_seq and the model's context."""
    return max(MIN_SEQ, min(max_seq or 1 << 30, model.context_length, max(data.p95_tokens, MIN_SEQ)))


def plan_training(hardware: HardwareFacts, env: EnvFacts, model: ModelFacts, data: DatasetFacts,
                  allow_cpu: bool = False, rank: int = 16, epochs: int = 2, max_seq: int = 0, seed: int = 42,
                  keep_checkpoints: int = 2, options: TrainingOptions | None = None, hyper: dict | None = None) -> Plan:
    """The plan; hyper (UNS-4, validated overrides): applied and checked by lora_fit.py, absent = the plan of before.
    FEAT-10: a vision-language base model's images count in the window, its plan is adjusted (lora_vision.py)."""
    import lora_vision
    vision = lora_vision.is_vision_folder(model.path)
    data = lora_vision.with_images(model.path, data) if vision else data
    if not hyper:
        plan = _plan(hardware, env, model, data, allow_cpu, rank, epochs, max_seq, seed, keep_checkpoints, options, {})
    else:
        def replan(variant_rank: int, variant: dict) -> Plan:
            return _plan(hardware, env, model, data, allow_cpu, variant_rank, epochs, max_seq, seed, keep_checkpoints,
                         options, variant)

        import lora_fit
        plan = replan(rank, hyper)
        lora_fit.apply(plan, hyper, env, hardware, model, wanted_length(model, data, max_seq), options)
        plan.notes += lora_fit.suggestions(replan, plan, hyper, rank, wanted_length(model, data, max_seq), EFFECTIVE_BATCH)
    if vision:
        lora_vision.adjust(plan, hyper or {})
    lora_ddp.arrange(plan, hardware, options or TrainingOptions(), hyper or {})   # FEAT-17 / PC-5.2: asked only
    return plan


def _plan(hardware: HardwareFacts, env: EnvFacts, model: ModelFacts, data: DatasetFacts, allow_cpu: bool, rank: int,
          epochs: int, max_seq: int, seed: int, keep_checkpoints: int, options: TrainingOptions | None,
          hyper: dict) -> Plan:
    plan = Plan(ok=False, lora_rank=rank, lora_alpha=2 * rank, epochs=epochs, seed=seed)
    options = options or TrainingOptions()
    chunked = estimate_chunked(choose(options, env, hardware))
    targets, dora = hyper.get("target_modules"), bool(hyper.get("use_dora"))     # the memory terms of UNS-4
    plan.estimated_disk_mb = estimate_disk_mb(model, rank, keep_checkpoints, targets)[0]
    if data.train == 0:
        plan.reason = "no training examples: run scripts/training/export_trajectories.py --opt-in first"
        return plan
    wanted = wanted_length(model, data, max_seq)
    gpu = hardware.best_gpu if hardware.accelerator else None
    if gpu is None:
        if not allow_cpu:
            plan.reason = ("no GPU detected (CUDA, ROCm, XPU or MPS): LoRA training on the CPU takes days for any "
                           f"useful model (--allow-cpu permits models up to {CPU_MAX_PARAMS_B}B parameters)")
            return plan
        if hyper.get("quantization") or model.params_b > CPU_MAX_PARAMS_B:   # FEAT-16: quantised layers need a GPU
            plan.reason = (f"quantization {hyper['quantization']}: a quantised base trains on a GPU, not on the CPU"
                           if hyper.get("quantization") else f"the model has {model.params_b:.1f}B parameters: too "
                           f"big for CPU training (max {CPU_MAX_PARAMS_B}B)")
            return plan
        plan.install = install_commands(env, hardware, False)
        if env.missing:
            plan.reason = f"missing in the training environment: {', '.join(env.missing)}"
            return plan
        seq = min(wanted, 1024)
        plan.__dict__.update(method="lora", device="cpu", dtype="fp32", seq_len=seq, batch_size=1,
                             grad_accum=EFFECTIVE_BATCH, budget_mb=hardware.ram_mb,
                             estimated_mb=estimate_mb(model, "none", seq, 1, rank, chunked, 0, targets, dora) * 2)
        plan.reason = _backend(plan, options, env, hardware)
        plan.ok = not plan.reason
        plan.notes.append("CPU training: expect hours even for a tiny model")
        return plan

    budget = int(gpu.free_mb * USABLE_SHARE)
    plan.budget_mb = budget
    plan.device = TORCH_DEVICE[hardware.accelerator]
    bf16 = gpu.bf16 if gpu.bf16 is not None else (gpu.compute_capability or 0) >= 8.0
    plan.dtype = "bf16" if bf16 else "fp16"
    # the smallest window that covers the wanted length first (capped by the model's context), then shorter ones
    covering = min(min([s for s in SEQ_CANDIDATES if s >= wanted] or [max(SEQ_CANDIDATES)]), max(model.context_length, MIN_SEQ))
    windows = sorted({min(s, covering) for s in SEQ_CANDIDATES if s <= covering} | {covering}, reverse=True)
    choice = None
    asked = hyper.get("quantization")                   # FEAT-16: a quantised base asked for, in that variant only
    if asked and not bitsandbytes_4bit(hardware):
        plan.reason = f"quantization {asked}: bitsandbytes has no quantised layers for {gpu.name} here"
        return plan
    for quant in (asked,) if asked else ("none", "4bit") if bitsandbytes_4bit(hardware) else ("none",):
        for seq in windows:
            if quant == "none" and seq < min(1024, wanted):
                break                                   # full-precision weights with a tiny window: prefer 4 bits
            for batch in BATCH_CANDIDATES:
                need = estimate_mb(model, quant, seq, batch, rank, chunked, 0, targets, dora)
                if need <= budget:
                    choice = (quant, seq, batch, need)
                    break
            if choice:
                break
        if choice:
            break
    if choice is None:
        smallest = estimate_mb(model, asked or "4bit", MIN_SEQ, 1, rank, chunked, 0, targets, dora)
        plan.reason = (f"not enough VRAM: even {f'QLoRA {asked}' if asked else '4-bit QLoRA'} with {MIN_SEQ} tokens "
                       f"needs about {smallest} MB, {budget} MB usable on {gpu.name}; use a smaller base model")
        return plan
    quant, seq, batch, need = choice
    plan.method = "lora" if quant == "none" else "qlora"
    plan.install = install_commands(env, hardware, quant != "none")
    missing = env.missing + (["bitsandbytes"] if quant != "none" and not env.has("bitsandbytes") else [])
    if asked:
        plan.notes.append(f"QLoRA base asked for: {asked} (the plan's own is nf4_dq, or 16-bit when it fits)")
    if env.python is None:
        plan.reason = "no Python environment with PyTorch + transformers found"
        return plan
    if missing:
        plan.reason = f"missing in {env.python}: {', '.join(missing)}"
        return plan
    plan.reason = _backend(plan, options, env, hardware)
    if plan.reason:
        return plan
    if plan.recompute == "auto":                    # selective recomputation: the layers the room left holds
        offload = OFFLOAD_BY_BUDGET and plan.backend == "carlegid_triton" and "offload" in plan.kernels and \
            plan.device == "cuda"
        plan.full_layers, plan.offload_layers = recompute_plan(model, seq, batch, need, budget, plan.backend, offload)
        need = estimate_mb(model, quant, seq, batch, rank, chunked, plan.full_layers, targets, dora, plan.backend,
                           plan.offload_layers)
    plan.__dict__.update(ok=True, seq_len=seq, batch_size=batch, grad_accum=max(1, math.ceil(EFFECTIVE_BATCH / batch)),
                         estimated_mb=need)
    if seq < data.p95_tokens:
        plan.notes.append(f"{seq} tokens per example: longer trajectories (p95 {data.p95_tokens}) are cut")
    if data.train < 50:
        plan.notes.append(f"only {data.train} training examples: the adapter will mostly memorize them")
    if data.validation == 0:
        plan.notes.append("no validation examples: overfitting cannot be measured")
    if not model.has_tools:
        plan.notes.append("the base model's chat template has no tool support: tool calls are rendered as text")
    return plan


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #

def format_plan(plan: Plan, hardware: HardwareFacts, env: EnvFacts, model: ModelFacts | None, data: DatasetFacts) -> str:
    gpu = hardware.best_gpu
    accelerator = hardware.accelerator.upper() if hardware.accelerator else ""
    lines = [f"Hardware: {accelerator + ' ' + gpu.name + f' ({gpu.free_mb} MB free of {gpu.total_mb} MB)' if gpu else 'no GPU'}, RAM {hardware.ram_mb} MB",
             f"Environment: {env.python or 'none with PyTorch + transformers'} "
             f"({', '.join(k + ' ' + (v or 'missing') for k, v in env.packages.items())})"]
    if model:
        lines.append(f"Base model: {model.path} ({model.model_type}, {model.params_b:.1f}B parameters, "
                     f"{model.n_layers} layers, context {model.context_length})")
    lines.append(f"Dataset: {data.train} train / {data.validation} validation examples, p95 ~{data.p95_tokens} tokens")
    if plan.ok:
        lines.append(f"PLAN: {plan.method.upper()} on {plan.device} ({plan.dtype}), rank {plan.lora_rank}, "
                     f"{plan.seq_len} tokens, batch {plan.batch_size} x {plan.grad_accum} accumulation, "
                     f"{plan.epochs} epochs; about {plan.estimated_mb} MB of {plan.budget_mb} MB; disk about "
                     f"{plan.estimated_disk_mb / 1024:.1f} GB")
        lines.append(f"Backend: {plan.backend} ({plan.backend_reason}); loss {'chunked' if plan.chunked_loss else 'full'}"
                     f", {'packed' if plan.packing else 'padded'} batches, recompute {plan.recompute}"
                     f"{f' ({plan.full_layers} layers kept)' if plan.full_layers else ''}"
                     f"{f', {plan.offload_layers} layer inputs in RAM' if plan.offload_layers else ''}, optimizer "
                     f"{plan.optim or 'default'}{', allocator ' + ' '.join(plan.alloc_env.values()) if plan.alloc_env else ''}"
                     f"{', kernels ' + ' '.join(plan.kernels) if plan.backend == 'carlegid_triton' else ''}")
    else:
        lines.append(f"CANNOT TRAIN: {plan.reason}")
    for command in plan.install:
        lines.append(f"  install: {command}")
    for note in plan.notes:
        lines.append(f"  note: {note}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Optional LoRA fine-tuning on CarlEgid's successful trajectories "
                                                 "(plan by default; --train to train; --export-ollama to import)")
    parser.add_argument("--base-model", help="LOCAL Hugging Face folder of the base model (never downloaded)")
    parser.add_argument("--data", default=str(DEFAULT_DATA), help="folder of train.jsonl / validation.jsonl")
    parser.add_argument("--out", help="run folder (default: data/training/lora/<model>-<date>)")
    parser.add_argument("--python", default="", help="training environment's python (default: steering.python / auto)")
    parser.add_argument("--rank", type=int, default=16)
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max-seq", type=int, default=0, help="cap of the tokens per example")
    parser.add_argument("--hyper", default="", help="UNS-4: the hyperparameter overrides as a JSON object (learning_rate, "
                        "lora_alpha, lora_dropout, target_modules, use_dora, use_rslora, loftq, lr_scheduler, optimizer, "
                        "warmup_ratio, gradient_accumulation, weight_decay, max_grad_norm); absent = the plan's own")
    parser.add_argument("--log-to", default="none", choices=("none", "tensorboard", "wandb_offline", "both"),
                        help="UNS-10: training logs in <run>/logs (W&B offline only); a missing library is named")
    parser.add_argument("--trust-remote-code", action="store_true", help="UNS-23: run the base model's own code "
                        "(auto_map); refused unless the owner approved its exact repository + commit")
    parser.add_argument("--backend", choices=BACKENDS, help="carlegid | peft | liger | unsloth | carlegid_triton | auto "
                        "(default: mlresearch.training_backend); a missing backend is reported, never installed")
    parser.add_argument("--search", type=int, default=0, metavar="TRIALS", help="with --train: a small budgeted "
                        "search of rank / learning rate on the validation loss (lora_search.py)")
    parser.add_argument("--recipe", metavar="FILE.yaml", help="CA-6: a LlamaFactory training recipe (sft); flags given win")
    parser.add_argument("--allow-cpu", action="store_true", help=f"allow CPU training (models up to {CPU_MAX_PARAMS_B}B)")
    parser.add_argument("--train", action="store_true", help="run the training (otherwise only the plan)")
    parser.add_argument("--sample-read", action="store_true", help="record that you read --data's sample.md (the "
                        "training waits for it: the examples are your conversations)")
    parser.add_argument("--resume", metavar="RUN_DIR", help="continue an interrupted run from its last checkpoint")
    parser.add_argument("--export-ollama", metavar="ADAPTER_DIR", help="write the Modelfile / commands for Ollama")
    parser.add_argument("--ollama-base", help="--export-ollama: the Ollama model built from the same base weights")
    parser.add_argument("--name", help="--export-ollama: name of the new Ollama model")
    parser.add_argument("--run", action="store_true", help="--export-ollama: also run the conversion and ollama create")
    parser.add_argument("--route", choices=ROUTES, default="adapter", help="--export-ollama: the adapter on its Ollama "
                        "base, merged into it as GGUF, or nvfp4: merged, an NVFP4 folder for vLLM")
    parser.add_argument("--quantize", choices=(*QUANTS, "auto"), help="--export-ollama --route merged: the GGUF "
                        "quantisation, or auto: chosen by measured perplexity (lora_quant_choice.py)")
    parser.add_argument("--perplexity-text", default="", help="--quantize auto: a held-out text (default: validation.jsonl)")
    parser.add_argument("--quant-margin", type=float, default=None, help="--quantize auto: margin over f16 (default 0.02)")
    parser.add_argument("--checkpoint", default="", help="--export-ollama: final (default), latest, best or a name")
    parser.add_argument("--imatrix", action="store_true", help="--export-ollama --route merged: importance matrix")
    parser.add_argument("--calibration", default="", help="--imatrix: a local text file (default: the run's train.jsonl)")
    parser.add_argument("--imatrix-ngl", type=int, default=0, help="--imatrix: layers on the GPU (default 0: CPU)")
    parser.add_argument("--threads", type=int, default=0, help="--imatrix: CPU threads (default: half the CPUs)")
    parser.add_argument("--list-checkpoints", metavar="RUN_DIR", help="a run's checkpoints: step, losses, size, time")
    parser.add_argument("--gpu-lease", action="store_true", help=argparse.SUPPRESS)     # the engine keeps the lease
    parser.add_argument("--worker", help=argparse.SUPPRESS)
    parser.add_argument("--from-checkpoint", help=argparse.SUPPRESS)
    lora_ddp.add_arguments(parser)                      # PC-5.2: --devices, --strategy, --join
    return parser


def _settings() -> Any:
    try:
        from engine.core.settings import get_settings
        return get_settings()
    except Exception:                                   # no readable configuration: the documented defaults
        from types import SimpleNamespace

        from engine.core.settings import MlResearchSettings
        return SimpleNamespace(mlresearch=MlResearchSettings(), paths=SimpleNamespace(data_dir=PROJECT_DIR / "data"))


def supervise_run(run_dir: Path, job: dict) -> int:
    """The supervisor of the run (engine/domains/science/mlresearch/training/supervisor.py) in this process."""
    from engine.domains.science.mlresearch.training import run_record
    from engine.domains.science.mlresearch.training.supervisor import live_probes, supervise, worker_launcher

    active = run_record.active_run(run_dir.parent)
    if active and active["handle"] != run_dir.name:
        print(f"Not started: {active['handle']} is running (one GPU job at a time)", file=sys.stderr)
        return 2
    print(f"Training in {job['python']} (log on screen); run folder: {run_dir}", flush=True)
    launch = worker_launcher(job["python"], Path(__file__).resolve(), run_dir / "plan.json")
    code = supervise(run_dir, job, launch, live_probes(run_dir))
    if code == 0:
        print(f"Next: python scripts/training/train_lora.py --export-ollama {run_dir / 'adapter'} --ollama-base <ollama model>")
    return code


def main(argv: list[str] | None = None, hardware: HardwareFacts | None = None, env: EnvFacts | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.worker or args.join:                 # FEAT-17 / PC-5.2: the worker; the other computer's node of a run
        return lora_ddp.run_worker(args.worker, args.from_checkpoint) if args.worker else \
            lora_ddp.join(args, _settings(), detect_env)
    if args.resume:
        run_dir = Path(args.resume).expanduser().resolve()
        job = json.loads((run_dir / "plan.json").read_text(encoding="utf-8")) if (run_dir / "plan.json").is_file() else {}
        if not job.get("limits"):
            print(f"{run_dir}: not a run folder of this version (plan.json with its limits missing)", file=sys.stderr)
            return 2
        import lora_fit                        # UNS-23: an approval revoked meanwhile turns the model's code off
        return supervise_run(run_dir, lora_fit.recheck_remote_code(run_dir, job))
    if args.list_checkpoints:
        run_dir = Path(args.list_checkpoints).expanduser().resolve()
        if not run_dir.is_dir():
            print(f"{run_dir}: not a run folder", file=sys.stderr)
            return 2
        print(format_rows(run_dir, list_checkpoints(run_dir)))
        return 0
    if args.export_ollama:
        if not args.ollama_base and args.route == "adapter":
            print("--export-ollama needs --ollama-base (the Ollama model of the same base weights)", file=sys.stderr)
            return 2
        environment = env or detect_env(args.python)
        return export_ollama(Path(args.export_ollama), args.ollama_base or "", args.name, args.run,
                             environment.python or sys.executable, args.base_model,
                             getattr(getattr(_settings(), "llamacpp", None), "binary", "") or "",
                             route=args.route, quantize=args.quantize or "", checkpoint=args.checkpoint,
                             imatrix=args.imatrix, calibration=args.calibration,
                             rounding=options_of(_settings()).merge_rounding,       # PC-5.1: the merge's rounding
                             offload={"ngl": args.imatrix_ngl, "threads": args.threads, "lease": args.gpu_lease},
                             **({"perplexity_text": args.perplexity_text, "quant_margin": args.quant_margin}
                                if args.quantize == "auto" else {}))
    if args.recipe and (code := lora_recipe_yaml.apply(args, build_parser(), argv, _settings())):
        return code                            # CA-6: the recipe's keys into args, its data imported and checked
    if args.sample_read:
        try:
            print(f"Sample confirmed as read: sha256 {confirm_sample(Path(args.data))[:16]}")
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 2
        return 0
    if not args.base_model:
        print("--base-model PATH is required: the local Hugging Face folder (safetensors) of the model to adapt.", file=sys.stderr)
        return 2
    base = Path(args.base_model).expanduser()
    if not base.is_dir():
        if re.fullmatch(r"[\w.-]+/[\w.-]+", args.base_model):
            print("Base models are never downloaded automatically. To get it yourself:\n"
                  f"  huggingface-cli download {args.base_model} --local-dir ~/models/hf/{args.base_model.split('/')[-1]}\n"
                  f"then pass --base-model ~/models/hf/{args.base_model.split('/')[-1]}", file=sys.stderr)
        else:
            print(f"{base}: folder not found", file=sys.stderr)
        return 2
    try:
        model = read_model(base)
    except (OSError, ValueError) as exc:
        print(f"Base model: {exc}", file=sys.stderr)
        return 2
    env = env or detect_env(args.python)
    hardware = hardware or detect_hardware(env.python)
    data = dataset_facts(Path(args.data))
    settings = _settings()
    from engine.domains.science.mlresearch.training import run_record
    limits = run_record.limits_of(settings, estimate_disk_mb(model, args.rank)[1])
    options = options_of(settings)
    options.backend, options.devices = args.backend or options.backend, args.devices or ""      # PC-5.2: Devices
    options.strategy = args.strategy or options.strategy
    options.measured = read_tuning(run_record.training_root(settings) / TUNING_FILE)   # I213 A6: what auto reads
    import lora_fit                            # UNS-4: the overrides, the run's configuration record
    try:
        hyper = lora_fit.parse_hyper(args.hyper) if args.hyper else {}
        logs = lora_fit.log_facts(args.log_to, env.python, package_versions)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    plan = plan_training(hardware, env, model, data, args.allow_cpu, args.rank, args.epochs, args.max_seq, args.seed,
                         int(limits["keep_checkpoints"]), options, hyper)
    print(format_plan(lora_recipe_yaml.adjust(plan, args, data), hardware, env, model, data))   # CA-6: batch, dtype, steps
    runs = measured_runs(run_record.runs_root(settings), run_record.hardware_fingerprint(hardware.to_dict()))
    print("\n".join(format_report(plan_report(asdict(plan), asdict(model), asdict(data), hardware.accelerator or "cpu",
                                              limits, runs, str(base.resolve())))))
    trust, untrusted = lora_fit.remote_code(base, lora_fit.approvals_root(settings)) if args.trust_remote_code \
        else ({}, "")                          # UNS-23: the engine passes it only for an approved model
    unread = sample_unread(Path(args.data)) or lora_fit.log_refusal(logs) or untrusted
    if unread:
        print(f"Before --train: {unread}")
    if not args.train:
        if plan.ok:
            print("Dry run: nothing trained. Add --train to start (it can take hours and keeps the GPU busy).")
        return 0 if plan.ok else 2
    if not plan.ok:
        return 2
    from lora_search import search_refusal
    if args.search and search_refusal(data.validation, args.search):
        print(f"Not searched: {search_refusal(data.validation, args.search)}", file=sys.stderr)
        return 2
    if unread:                                 # I213 F1 (sample unread), UNS-10 (a log library), UNS-23 (no approval)
        print(f"Not trained: {unread}", file=sys.stderr)
        return 2
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    out_dir = Path(args.out) if args.out else run_record.runs_root(settings) / f"{base.name}-{stamp}"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_dir = out_dir.resolve()
    job = {"plan": lora_fit.plan_record(plan), "model": asdict(model), "base_model": str(base.resolve()),
           "data_dir": str(Path(args.data).resolve()), "out_dir": str(out_dir), "python": env.python,
           "seed": plan.seed, "limits": limits, "project": str(PROJECT_DIR)}
    if hyper:
        job["hyper"] = hyper                   # UNS-4: the worker reads the overrides from here
    if logs:
        job["logging"] = {"to": logs["to"]}    # UNS-10: lora_scalars.py writes them
    job.update(trust, **lora_recipe_yaml.job_fields(args, plan), **lora_ddp.job_fields(plan))   # UNS-23, CA-6, PC-5.2

    def start(run_dir: Path, run_job: dict) -> int:
        (run_dir / "plan.json").write_text(json.dumps(run_job, indent=1), encoding="utf-8")
        lora_fit.record_config(run_dir, run_job, args.max_seq)
        run_record.write_reproducibility(run_dir, env.python, run_job, hardware.to_dict())
        return supervise_run(run_dir, run_job)
    if not args.search:
        return start(out_dir, job)
    from lora_search import run_search, trial_grid
    result = run_search(out_dir, job, trial_grid(plan.lora_rank, plan.learning_rate, args.search), start,
                        store=out_dir.parent.parent / "mlruns")
    return 0 if result["winner"] else 2


if __name__ == "__main__":
    sys.exit(main())
