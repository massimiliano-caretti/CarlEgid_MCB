"""
Which fine-tuning backend a run uses and which memory options it gets (I213 A5, A7), pure planning: facts in,
choices out, nothing imported from the training environment and nothing ever installed.

Backends (`--backend`, setting mlresearch.training_backend):
  carlegid  CarlEgid's own path: chunked cross-entropy (lora_loss.py), optional padding-free packing
            (lora_packing.py), optional selective recomputation, the allocator / optimizer options below.
  peft      the plain reference: PEFT LoRA / QLoRA through the HF Trainer, full logits, padded batches, the HF
            default optimizer, no allocator setting (the baseline every optimisation is measured against, T55).
  liger     the plain path plus Liger kernels (use_liger_kernel: its fused linear cross-entropy, RMSNorm, RoPE,
            SwiGLU) when liger-kernel is installed in the training environment.
  unsloth   Unsloth's FastLanguageModel loader and its LoRA, only when unsloth + unsloth_zoo are installed (in an
            environment of their own: they pin torch / transformers).
  carlegid_triton  CarlEgid's path with CarlEgid's own kernels (carlegid_kernels/, written from scratch, TRK-1):
            fused linear + cross-entropy, RMSNorm, RoPE, SwiGLU in Triton; the QLoRA projections, the q / k / v
            group and the whole MLP each in one autograd step; padding-free packed steps with variable-length
            attention; the saved activations in pinned CPU memory. Only what the end-to-end measurement KEPT is
            on (carlegid_kernels.registry), each with a PyTorch fallback; QLoRA keeps the norms and embeddings in
            the compute dtype (no fp32 copy of them) and loads without transformers' allocator warm-up. LoRA
            dropout runs inside the fused steps (carlegid_kernels/dropout.py, no mask stored).
  auto      the best MEASURED backend on this machine at an equal loss: tuning.json written by
            lora_backend_bench.py (lora_tuning.py: keyed by hardware + versions, stale when they change); without a
            valid measurement that is carlegid.
A backend whose packages are missing is never substituted silently: the plan cannot run and says what to install.

Memory options (setting conventions: on only when the numerics are unchanged, otherwise opt-in):
  - chunked loss: on (equal loss, tested);
  - selective recomputation: auto (the same gradients; the layers the free VRAM holds are not recomputed, measured
    +30% tokens/s on Qwen3-1.7B with carlegid_triton, 2026-11-30; an out-of-memory error recomputes all again);
  - packing, 8-bit / paged optimizer: opt-in;
  - compile (I213 A4, lora_compile.py): OFF, opt-in (mlresearch.training_compile): one torch.compile region per
    decoder layer on a CUDA / ROCm GPU, the padded batches cut to a few fixed widths; never with packed rows (they
    stay eager) nor with unsloth (its own loader compiles); its GPU A/B is still to run
    (docs/research/2026-11-30-training-engine-measured.md, I213 A4);
  - PC-5.1 own techniques (lora_techniques.py): compact_rows, precise_loss, step_report, recompute_measured, each
    OFF until the owner's GPU measurement (bench_pc51.py) keeps it; nonfinite_limit; merge_rounding of an export;
  - allocator: expandable segments on NVIDIA CUDA only (PYTORCH_ALLOC_CONF from torch 2.9, PYTORCH_CUDA_ALLOC_CONF
    before), never on ROCm / XPU / MPS / CPU; a value the owner already set in the environment is kept.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

BACKENDS = ("auto", "carlegid", "peft", "liger", "unsloth", "carlegid_triton")
OWN = ("carlegid", "carlegid_triton")
OPTIONAL_PACKAGES = ("liger_kernel", "unsloth", "unsloth_zoo", "triton")
LICENCES = {"liger_kernel": "BSD-2-Clause", "unsloth": "Apache-2.0", "unsloth_zoo": "LGPL-3.0"}
OPTIMIZERS = ("default", "8bit", "paged_8bit")
RECOMPUTE = ("all", "auto")
EVAL_BF16 = ("off", "auto")                    # INF-9: a QLoRA run's last evaluation in bf16 (lora_eval_bf16.py)
DEQUANT_CACHE = ("auto", "on", "off")          # PC-1.D: carlegid_triton's dequant_cache kernel
MERGE_ROUNDINGS = ("auto", "nearest", "stochastic", "float32")   # PC-5.1: lora_export.ROUNDINGS (torch-free here)
SMALL_CARD_MB = 8704                           # cards up to 8 GB (+ rounding): auto = the cache off there
HF_OPTIM = {"8bit": "adamw_bnb_8bit", "paged_8bit": "paged_adamw_8bit"}
EXPANDABLE = "expandable_segments:True"
UNSLOTH_ENV = ("conda create -n carlegid_unsloth python=3.11 -y",
               "conda run -n carlegid_unsloth python -m pip install unsloth unsloth_zoo",
               "then pass --python ~/miniforge3/envs/carlegid_unsloth/bin/python (or set steering.python)")


@dataclass
class TrainingOptions:
    backend: str = "auto"
    chunked_loss: bool = True
    packing: bool = False
    optimizer: str = "default"
    allocator: bool = True
    recompute: str = "auto"
    compile: bool = False                      # I213 A4: torch.compile per decoder layer (off until its A/B)
    gpus: int = 1                              # FEAT-17: mlresearch.training_gpus (lora_ddp.choose)
    strategy: str = "auto"                     # PC-5.2: mlresearch.training_strategy (auto = ddp | ddp | fsdp)
    machines: list = field(default_factory=list)   # PC-5.2: mlresearch.training_machines ([{address, port}])
    this_machine: int = 0                      # PC-5.2: mlresearch.training_this_machine (its position there)
    devices: str = ""                          # PC-5.2: the run's Devices choice ("" = the settings), not a setting
    eval_bf16: str = "auto"                    # INF-9: mlresearch.training_eval_bf16 (off | auto)
    dequant_cache: str = "auto"                # PC-1.D: mlresearch.training_dequant_cache (auto | on | off)
    compact_rows: bool = False                 # PC-5.1 (lora_techniques.py): every one off by default
    precise_loss: bool = False
    step_report: bool = False
    recompute_measured: bool = False
    nonfinite_limit: int = 3                   # PC-5.1: skipped non-finite steps in a row that stop the run
    merge_rounding: str = "auto"               # PC-5.1: an export's merge (lora_export.ROUNDINGS; auto = TRK-2's rule)
    grpo_rollout: str = "off"                  # FEAT-11: GRPO's answers: off | vllm | llama_server (grpo_rollout.py)
    measured: dict | None = None               # tuning.json (lora_tuning.read), not a setting


@dataclass
class BackendChoice:
    backend: str = ""
    reason: str = ""
    refusal: str = ""                          # "" = usable
    install: list[str] = field(default_factory=list)
    chunked_loss: bool = False
    packing: bool = False
    optim: str = ""                            # "" = the HF Trainer's default
    alloc_env: dict[str, str] = field(default_factory=dict)
    recompute: str = "all"
    liger: bool = False
    kernels: list[str] = field(default_factory=list)     # carlegid_triton: the kernels switched on
    base_dtype: str = ""                       # "compute": QLoRA keeps norms / embeddings in bf16 (carlegid_triton)
    compile: bool = False                      # I213 A4: decoder layers compiled, batches padded to fixed widths
    eval_bf16: str = "off"                     # INF-9: a QLoRA run's last evaluation in bf16 (auto) when it fits
    techniques: dict = field(default_factory=dict)       # PC-5.1 (lora_techniques.choose): {} = every one off
    notes: list[str] = field(default_factory=list)


def _version(text: str | None) -> tuple[int, ...]:
    parts = []
    for piece in str(text or "").split(".")[:2]:
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def options_of(settings: Any) -> TrainingOptions:
    """mlresearch.training_* settings (absent ones: the defaults above)."""
    ml = getattr(settings, "mlresearch", None)
    defaults = TrainingOptions()
    pick = {name: getattr(ml, f"training_{name}", getattr(defaults, name)) for name in defaults.__dict__
            if name not in ("measured", "devices")}
    if pick["backend"] not in BACKENDS:
        pick["backend"] = defaults.backend
    if pick["optimizer"] not in OPTIMIZERS:
        pick["optimizer"] = defaults.optimizer
    if pick["recompute"] not in RECOMPUTE:
        pick["recompute"] = defaults.recompute
    if pick["eval_bf16"] is False:                 # YAML reads a bare off as false
        pick["eval_bf16"] = "off"
    if pick["eval_bf16"] not in EVAL_BF16:
        pick["eval_bf16"] = defaults.eval_bf16
    if isinstance(pick["dequant_cache"], bool):    # YAML reads a bare on / off as true / false
        pick["dequant_cache"] = "on" if pick["dequant_cache"] else "off"
    if pick["dequant_cache"] not in DEQUANT_CACHE:
        pick["dequant_cache"] = defaults.dequant_cache
    limit = pick["nonfinite_limit"]
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        pick["nonfinite_limit"] = defaults.nonfinite_limit
    if pick["merge_rounding"] not in MERGE_ROUNDINGS:
        pick["merge_rounding"] = defaults.merge_rounding
    from grpo_rollout import normalise                  # FEAT-11: a bare off (YAML false) or a name
    pick["grpo_rollout"] = normalise(pick["grpo_rollout"])
    return TrainingOptions(**pick)


def _dequant_cache(kernels: list[str], mode: str, hardware: Any, notes: list[str]) -> list[str]:
    """PC-1.D (owner 2026-12-10): the dequantisation cache brought no measurable speed on an 8 GB card (1,863 against
    1,861 tokens/s) and held 5,182 MB against 2,322 MB, so `auto` leaves it off on cards up to 8 GB and on above;
    `on` / `off` force it. An unknown card size keeps the registry's choice."""
    if "dequant_cache" not in kernels or mode == "on":
        return kernels
    gpu = getattr(hardware, "best_gpu", None)
    total = int(getattr(gpu, "total_mb", 0) or 0)
    if mode == "off" or (mode == "auto" and 0 < total <= SMALL_CARD_MB):
        why = "training_dequant_cache off" if mode == "off" else \
            f"a card of {round(total / 1024)} GB: same speed without it, about 2.9 GB less video memory " \
            "(training_dequant_cache: on brings it back)"
        notes.append(f"dequantisation cache off: {why}")
        return [name for name in kernels if name != "dequant_cache"]
    return kernels


def allocator_env(accelerator: str, torch_version: str | None) -> dict[str, str]:
    """The allocator setting of this backend ({} where it is unknown or unsafe)."""
    if accelerator != "cuda":
        return {}
    name = "PYTORCH_ALLOC_CONF" if _version(torch_version) >= (2, 9) else "PYTORCH_CUDA_ALLOC_CONF"
    return {name: EXPANDABLE}


def _missing(env: Any, names: tuple[str, ...]) -> list[str]:
    return [name for name in names if not env.has(name)]


def choose(options: TrainingOptions, env: Any, hardware: Any, method: str = "lora") -> BackendChoice:
    """The backend of the run and what it switches on (refusal != '' when it cannot run here)."""
    requested = options.backend if options.backend in BACKENDS else "auto"
    accelerator = hardware.accelerator
    choice = BackendChoice(backend="carlegid" if requested == "auto" else requested, reason=f"asked for {requested}")
    if requested == "auto":
        from lora_tuning import pick
        measured = pick(options.measured, hardware, env.python, getattr(env, "packages", {}) or {})
        choice.notes += measured.notes
        if measured.backend:
            choice.backend, choice.reason = measured.backend, measured.reason
        else:
            choice.reason = f"auto: {measured.reason}, CarlEgid's own path"
    python = env.python or "<training python>"
    if choice.backend == "liger":
        if accelerator not in ("cuda", "hip"):
            choice.refusal = "the liger backend needs Triton on an NVIDIA (CUDA) or AMD (ROCm) GPU"
        elif _missing(env, ("liger_kernel",)):
            choice.refusal = f"liger-kernel is not installed in {python}"
            choice.install = [f"{python} -m pip install liger-kernel   # BSD-2-Clause"]
        choice.liger = True
    elif choice.backend == "unsloth":
        missing = _missing(env, ("unsloth", "unsloth_zoo"))
        if accelerator != "cuda":
            choice.refusal = "the unsloth backend is supported here only on an NVIDIA (CUDA) GPU"
        elif missing:
            choice.refusal = f"{' + '.join(missing)} not installed in {python}"
            choice.install = list(UNSLOTH_ENV)
            choice.notes.append("licences: unsloth Apache-2.0, unsloth_zoo LGPL-3.0")
    own = choice.backend in OWN
    if choice.backend == "carlegid_triton":
        from carlegid_kernels.registry import kept
        choice.kernels = _dequant_cache(kept(), options.dequant_cache, hardware, choice.notes)
        choice.base_dtype = "compute"            # measured: the fp32 copy of peft's preparation costs ~30% (TRK-0)
        if accelerator not in ("cuda", "hip") or not env.has("triton"):
            choice.notes.append("carlegid_triton without Triton on a CUDA / ROCm GPU: the PyTorch fallback of each kernel")
    choice.chunked_loss = own and options.chunked_loss
    if own and options.packing:
        version = env.packages.get("transformers") if hasattr(env, "packages") else None
        from lora_packing import packing_supported
        if packing_supported(version):
            choice.packing = True
        else:
            choice.notes.append(f"packing off: transformers {version} has no boundary-aware packed attention "
                                "(needs >= 4.53); padded batches grouped by length instead")
    choice.recompute = options.recompute if own else "all"
    if options.compile:                                 # I213 A4: only where the shapes can stay fixed
        if choice.packing:
            choice.notes.append("compile off: packed rows change shape every step (they stay eager)")
        elif choice.backend == "unsloth":
            choice.notes.append("compile off: unsloth's loader compiles its own way")
        elif accelerator not in ("cuda", "hip"):
            choice.notes.append("compile off: only on a CUDA / ROCm GPU")
        else:
            choice.compile = True
    if choice.backend != "peft":
        if options.optimizer != "default":
            if accelerator == "cuda" and env.has("bitsandbytes"):
                choice.optim = HF_OPTIM[options.optimizer]
            else:
                choice.notes.append(f"optimizer {options.optimizer} needs bitsandbytes on an NVIDIA GPU: the default "
                                    "optimizer is used")
        if options.allocator:
            choice.alloc_env = allocator_env(accelerator, env.packages.get("torch") if hasattr(env, "packages") else None)
    if method == "qlora" and accelerator in ("cuda", "hip"):   # INF-9: the quantised base is not what gets served
        choice.eval_bf16 = options.eval_bf16
    if method == "qlora" and choice.backend == "unsloth":
        choice.notes.append("unsloth loads the 4-bit base itself (load_in_4bit)")
    from lora_techniques import choose as techniques_of               # PC-5.1: each one off by default
    choice.techniques = techniques_of(options, choice.backend, choice.chunked_loss, choice.recompute, accelerator,
                                      choice.kernels, choice.notes)
    return choice


def estimate_chunked(choice: BackendChoice) -> bool:
    """Whether the memory estimate may count the chunked logits (own chunked loss, Liger's or Unsloth's fused one)."""
    return choice.chunked_loss or choice.liger or choice.backend == "unsloth" or "cross_entropy" in choice.kernels
