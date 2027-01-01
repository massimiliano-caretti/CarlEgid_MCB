"""
UNS-4: the optional hyperparameters of a LoRA / QLoRA run (finetune_read plan, finetune_run start, the Training page,
scripts/training/train_lora.py --hyper). Standard library only: the engine, the plan script and the page share it.

  FIELDS              every override with its type, bounds and what the plan does without it (the one catalogue the
                      tools' argument schema, the page's form and the YAML config are made from)
  validate(raw)       the overrides normalised; ValueError naming every value out of bounds
  compatibility(...)  why this plan cannot use them here (installed peft, backend, method), "" when it can
  resolved(...)       every value the run trains with, overridden or the plan's own (the run's config record)

An absent override leaves the plan exactly as before: the plan and the worker read a value only when it is given.
"""

from __future__ import annotations

import re
from typing import Any

ALL_LINEAR = "all-linear"
DEFAULT_TARGETS = ("q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj")
SCHEDULERS = ("linear", "cosine", "cosine_with_restarts", "polynomial", "constant", "constant_with_warmup",
              "inverse_sqrt")
OPTIMIZERS = ("default", "adamw_torch", "adamw_torch_fused", "adafactor", "sgd", "adamw_bnb_8bit",
              "paged_adamw_8bit", "paged_adamw_32bit")
BNB_OPTIMIZERS = ("adamw_bnb_8bit", "paged_adamw_8bit", "paged_adamw_32bit")
MODULE_NAME = re.compile(r"^[A-Za-z_][\w.]{0,63}$")
MAX_TARGETS = 32
MAX_LAYER = 511                            # FEAT-14: layers_to_transform, numbers 0 .. MAX_LAYER
# FEAT-16: the quantised base of a QLoRA run (bitsandbytes): 4-bit NF4 or FP4, with (_dq) or without double
# quantisation of the scales, or 8-bit (LLM.int8). Absent: 16-bit LoRA when it fits, else nf4_dq (the plan of before)
QUANTIZATIONS = ("nf4_dq", "nf4", "fp4_dq", "fp4", "int8")
DEFAULT_QUANTIZATION = "nf4_dq"
LOFTQ_QUANTIZATIONS = ("nf4_dq", "nf4")    # peft's LoftQ initialisation reads NF4 weights only
# FEAT-16: the compute precision (absent: bf16 when the GPU has it, else fp16) and the adapter's initialisation from
# the base weights (absent: peft's own, B = 0). PiSSA: the top singular vectors of each adapted weight; OLoRA: its QR
# factors. Both move that part out of the base, and the saved adapter is converted back (scripts/training/lora_variants.py)
COMPUTE_DTYPES = ("bf16", "fp16")
LORA_INITS = ("pissa", "olora")
FP8_REFUSAL = ("FP8 training is not offered: it needs FP8 tensor cores (compute capability 8.9 or later: Ada, Hopper, "
               "Blackwell; an RTX 30 series GPU is 8.6) and an FP8 training library (Transformer Engine or torchao), "
               "which CarlEgid does not install; choose bf16 or fp16")
# The first peft release with each option (its LoraConfig field / helper)
PEFT_SINCE = {"use_rslora": (0, 7), "use_dora": (0, 9), "loftq": (0, 10), "lora_init": (0, 11)}


class Field:
    """One override (a plain class: no dataclass generation at import, the tools' specs import this module)."""

    __slots__ = ("kind", "summary", "default", "brief", "low", "high", "choices")

    def __init__(self, kind: str, summary: str, default: str, brief: str, low: float | None = None,
                 high: float | None = None, choices: tuple[str, ...] = ()):
        self.kind = kind                   # number | integer | boolean | choice | modules | layers
        self.summary = summary             # the page's label
        self.default = default             # what the plan does without the override (shown, never applied)
        self.brief = brief                 # the tools' argument description (find_tools: kept short)
        self.low, self.high, self.choices = low, high, choices


FIELDS: dict[str, Field] = {
    "learning_rate": Field("number", "Peak learning rate", "2e-4", "absent 2e-4", 1e-7, 1e-2),
    "lora_alpha": Field("integer", "LoRA alpha (scaling = alpha / rank)", "2 x rank", "absent 2 x rank", 1, 4096),
    "lora_dropout": Field("number", "Dropout on the LoRA input", "0.05 (unsloth backend: 0)", "absent 0.05", 0.0, 0.5),
    "target_modules": Field("modules", "Linear modules that get an adapter, or all-linear",
                            "all-linear (unsloth backend: the 7 attention and MLP projections)",
                            "module names or [all-linear] (absent)"),
    "use_dora": Field("boolean", "DoRA: weight-decomposed LoRA (more memory, slower steps)", "off", "DoRA"),
    "use_rslora": Field("boolean", "Rank-stabilised LoRA: scaling alpha / sqrt(rank)", "off", "rank-stabilised LoRA"),
    "loftq": Field("boolean", "LoftQ initialisation of the adapter against the 4-bit base (QLoRA only)", "off",
                   "LoftQ init, QLoRA only"),
    "quantization": Field("choice", "Quantised base (QLoRA): 4-bit NF4 or FP4, _dq = double quantisation of the "
                          "scales, or 8-bit (int8)", "16-bit when it fits, else nf4_dq",
                          "QLoRA base; absent: 16-bit if it fits, else nf4_dq", choices=QUANTIZATIONS),
    "compute_dtype": Field("choice", "Compute precision: bf16 or fp16 (FP8 training is not offered: it needs FP8 "
                           "tensor cores, compute capability 8.9 or later)", "bf16 when the GPU has it, else fp16",
                           "absent: bf16 if the GPU has it, else fp16; no fp8", choices=COMPUTE_DTYPES),
    "lora_init": Field("choice", "Adapter initialisation from the base weights: PiSSA (16-bit base only) or OLoRA",
                       "peft's own (B = 0)", "pissa (16-bit base) | olora; absent: peft's own", choices=LORA_INITS),
    "layers": Field("layers", "Only these decoder layers get an adapter (e.g. 20-27, or 0,4,8)", "every layer",
                    "layer numbers or ranges, absent: all"),
    "lr_scheduler": Field("choice", "Learning-rate schedule", "cosine", "absent cosine", choices=SCHEDULERS),
    "optimizer": Field("choice", "Optimizer (the HF Trainer's names)",
                       "mlresearch.training_optimizer, else the Trainer's default", "absent: the plan's",
                       choices=OPTIMIZERS),
    "warmup_ratio": Field("number", "Share of the steps spent warming up", "0.05", "absent 0.05", 0.0, 0.5),
    "gradient_accumulation": Field("integer", "Batches per optimizer step", "16 examples per step / batch",
                                   "absent 16 / batch", 1, 1024),
    "weight_decay": Field("number", "AdamW weight decay", "0 (the Trainer's default)", "absent 0", 0.0, 1.0),
    "max_grad_norm": Field("number", "Gradient clipping norm (0 = none)", "1.0 (the Trainer's default)",
                           "absent 1.0", 0.0, 100.0),
    # FEAT-9: DPO on pairs of a preferred and a rejected answer (scripts/training/lora_dpo.py); FEAT-12: cpt, continued
    # pre-training on raw text (scripts/training/lora_cpt.py); FEAT-13: orpo, simpo and kto (scripts/training/lora_prefs.py);
    # FEAT-11: grpo, groups of answers scored by verifiable checks (scripts/training/lora_grpo.py)
    "objective": Field("choice", "Objective: learn the answers (SFT); prefer the chosen answer (DPO, or ORPO "
                       "and SimPO without a reference pass); good / bad answers (KTO); read raw text (continued pre-training); "
                       "answers scored by checks (GRPO)",
                       "sft", "sft | dpo | orpo | simpo (pairs) | kto (good/bad) | cpt (text) | grpo (checks)",
                       choices=("sft", "dpo", "orpo", "simpo", "kto", "cpt", "grpo")),
    "dpo_beta": Field("number", "DPO / KTO beta: how strongly the preferences pull away from the base", "0.1",
                      "DPO / KTO, absent 0.1", 0.01, 1.0),
    # FEAT-14: every weight trained (with layers: the chosen layers' weights), scripts/training/lora_full.py
    "full_finetune": Field("boolean", "Full fine-tuning: train every weight, not an adapter (much more memory)",
                           "off (LoRA)", "train every weight"),
}


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #

def _targets(value: Any) -> Any:
    """target_modules: a list of names (or a comma-separated text); ["all-linear"] / "all-linear" -> ALL_LINEAR."""
    names = [part.strip() for part in value.split(",")] if isinstance(value, str) else value
    if not isinstance(names, (list, tuple)) or not names:
        raise ValueError("a list of module names, or all-linear")
    names = [str(name).strip() for name in names if str(name).strip()]
    if names == [ALL_LINEAR]:
        return ALL_LINEAR
    bad = [name for name in names if not MODULE_NAME.match(name)]
    if bad or not names or len(names) > MAX_TARGETS:
        raise ValueError(f"1 to {MAX_TARGETS} module names such as q_proj (not {', '.join(bad) or 'none'})")
    return list(dict.fromkeys(names))


def _layers(value: Any) -> list[int]:
    """FEAT-14: "20-27, 30" or [20, 21] -> the sorted layer numbers (0 .. MAX_LAYER)."""
    parts = value.split(",") if isinstance(value, str) else value
    if not isinstance(parts, (list, tuple)) or not parts:
        raise ValueError("layer numbers or ranges, e.g. 20-27 or 0,4,8")
    found: set[int] = set()
    for part in parts:
        text = str(part).strip()
        low, _, high = text.partition("-")
        if not low.strip().isdigit() or (high and not high.strip().isdigit()):
            raise ValueError(f"{text!r} is not a layer number or a range")
        first, last = int(low), int(high) if high else int(low)
        if first > last or last > MAX_LAYER:
            raise ValueError(f"{text!r}: layers 0 to {MAX_LAYER}, the lower first")
        found.update(range(first, last + 1))
    return sorted(found)


def _one(name: str, field: Field, value: Any) -> Any:
    if field.kind == "boolean":
        if isinstance(value, bool):
            return value
        raise ValueError("true or false")
    if field.kind == "choice":
        if str(value) in field.choices:
            return str(value)
        if name == "compute_dtype" and str(value).lower().startswith(("fp8", "float8")):
            raise ValueError(FP8_REFUSAL)                # FEAT-16: asked for, answered plainly
        raise ValueError(f"one of {', '.join(field.choices)}")
    if field.kind == "modules":
        return _targets(value)
    if field.kind == "layers":
        return _layers(value)
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError("a number")
    try:
        number = float(value)
    except ValueError:
        raise ValueError("a number") from None
    if field.kind == "integer":
        if number != int(number):
            raise ValueError("a whole number")
        number = int(number)
    if not (field.low <= number <= field.high):
        raise ValueError(f"between {field.low:g} and {field.high:g}")
    return number


def validate(raw: dict | None) -> dict:
    """The given overrides, normalised (absent / None keys left out); ValueError lists every refused value."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("hyperparameters: a mapping of name -> value")
    clean, problems = {}, []
    for name, value in raw.items():
        field = FIELDS.get(name)
        if field is None:
            problems.append(f"{name}: unknown (known: {', '.join(FIELDS)})")
            continue
        if value is None:
            continue
        try:
            clean[name] = _one(name, field, value)
        except ValueError as exc:
            problems.append(f"{name}: {exc}")
    if problems:
        raise ValueError("hyperparameters refused: " + "; ".join(problems))
    return clean


def of_arguments(args: dict) -> dict:
    """The overrides among a tool call's (or a page form's) arguments, validated."""
    return validate({name: args[name] for name in FIELDS if args.get(name) is not None})


# --------------------------------------------------------------------------- #
# What the installed packages, the backend and the method allow
# --------------------------------------------------------------------------- #

def _version(text: Any) -> tuple[int, ...]:
    parts = []
    for piece in str(text or "").split(".")[:2]:
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def compatibility(hyper: dict, method: str, backend: str, packages: dict, accelerator: str,
                  has_safetensors: bool = True) -> str:
    """Why these overrides cannot run with this plan here ("" = they can). Nothing is installed or substituted."""
    peft = packages.get("peft")
    for name, since in PEFT_SINCE.items():
        if hyper.get(name) and peft and peft != "unknown" and _version(peft) < since:
            return f"{name} needs peft >= {'.'.join(map(str, since))} (installed: {peft})"
    if backend == "unsloth":
        for name in ("use_dora", "loftq", "lora_init"):
            if hyper.get(name):
                return (f"{name} is not offered by the unsloth backend's loader: choose the carlegid, peft or liger "
                        "backend (mlresearch.training_backend)")
        if hyper.get("target_modules") == ALL_LINEAR:
            return "the unsloth backend takes a list of module names, not all-linear"
    if hyper.get("loftq"):
        if method != "qlora":
            return ("LoftQ initialises the adapter against the 4-bit base: this plan trains a 16-bit base (lora), "
                    "where LoftQ does nothing useful")
        if hyper.get("use_dora"):
            return "LoftQ with DoRA is not supported by peft's LoftQ initialisation"
        if hyper.get("quantization", DEFAULT_QUANTIZATION) not in LOFTQ_QUANTIZATIONS:
            return f"LoftQ initialises the adapter against NF4 weights only (quantization {hyper['quantization']})"
        if not has_safetensors:
            return "LoftQ reads the base weights from *.safetensors files: this model folder has none"
    if hyper.get("full_finetune"):                       # FEAT-14: no adapter, so none of its options
        given = [name for name in ("use_dora", "use_rslora", "loftq", "quantization", "lora_init") if hyper.get(name)]
        if given:
            return f"{', '.join(given)}: LoRA options, and full fine-tuning trains no adapter"
    init = hyper.get("lora_init")                        # FEAT-16: PiSSA / OLoRA
    if init:
        if hyper.get("loftq"):
            return f"lora_init {init} and LoftQ are two initialisations of the adapter: choose one"
        if hyper.get("use_dora"):
            return f"lora_init {init} with DoRA: the trained adapter could not be converted back for the original base"
        if init == "pissa" and method == "qlora":
            return ("lora_init pissa splits the 16-bit weights, and this plan trains a quantised base (QLoRA): choose "
                    "olora, which works on a quantised base, or a model whose 16-bit LoRA fits")
    if hyper.get("compute_dtype") and accelerator == "cpu":
        return f"compute_dtype {hyper['compute_dtype']}: a CPU run trains in fp32"
    quantization = hyper.get("quantization")             # FEAT-16: the quantised base of a QLoRA run
    if quantization:
        if backend == "unsloth" and quantization != DEFAULT_QUANTIZATION:
            return (f"quantization {quantization}: the unsloth backend loads its own NF4 base; choose the carlegid, "
                    "peft or liger backend (mlresearch.training_backend)")
        if not packages.get("bitsandbytes"):
            return f"quantization {quantization} needs bitsandbytes in the training Python"
        if quantization == "int8" and accelerator not in ("cuda", "hip"):
            return "quantization int8 needs bitsandbytes' 8-bit layers on an NVIDIA (CUDA) or AMD (ROCm) GPU"
    optimizer = hyper.get("optimizer")
    if optimizer in BNB_OPTIMIZERS and (accelerator != "cuda" or not packages.get("bitsandbytes")):
        return f"optimizer {optimizer} needs bitsandbytes on an NVIDIA (CUDA) GPU"
    return ""


# --------------------------------------------------------------------------- #
# The values a run trains with
# --------------------------------------------------------------------------- #

def resolved(plan: dict, hyper: dict) -> dict:
    """Every hyperparameter of the run: the override, else what the plan and the worker use without one."""
    unsloth = plan.get("backend") == "unsloth"
    return {"learning_rate": plan.get("learning_rate"), "lora_alpha": plan.get("lora_alpha"),
            "lora_dropout": hyper.get("lora_dropout", 0.0 if unsloth else 0.05),
            "target_modules": hyper.get("target_modules", list(DEFAULT_TARGETS) if unsloth else ALL_LINEAR),
            "use_dora": bool(hyper.get("use_dora", False)), "use_rslora": bool(hyper.get("use_rslora", False)),
            "loftq": bool(hyper.get("loftq", False)), "lr_scheduler": hyper.get("lr_scheduler", "cosine"),
            "optimizer": plan.get("optim") or "default", "warmup_ratio": hyper.get("warmup_ratio", 0.05),
            "gradient_accumulation": plan.get("grad_accum"), "weight_decay": hyper.get("weight_decay", 0.0),
            "max_grad_norm": hyper.get("max_grad_norm", 1.0),
            **({"quantization": hyper.get("quantization", DEFAULT_QUANTIZATION)}
               if plan.get("method") == "qlora" or "quantization" in hyper else {}),
            **({"full_finetune": True} if hyper.get("full_finetune") else {}),
            **({"compute_dtype": plan.get("dtype")} if "compute_dtype" in hyper else {}),
            **({"lora_init": hyper["lora_init"]} if hyper.get("lora_init") else {})}


def describe() -> list[dict]:
    """The catalogue for a form: name, kind, summary, bounds or choices, and the plan's own choice."""
    rows = []
    for name, field in FIELDS.items():
        row: dict[str, Any] = {"name": name, "kind": field.kind, "summary": field.summary, "default": field.default}
        if field.low is not None:
            row.update(min=field.low, max=field.high)
        if field.choices:
            row["choices"] = list(field.choices)
        rows.append(row)
    return rows


def schema_properties() -> dict:
    """
    The JSON Schema properties of the overrides (the tools' operation arguments, read through find_tools): short, the
    bounds left to validate(), which names them in its refusal.
    """
    props: dict[str, dict] = {}
    for name, field in FIELDS.items():
        if field.kind == "modules":
            props[name] = {"type": "array", "items": {"type": "string"}, "description": field.brief}
            continue
        if field.kind == "layers":
            props[name] = {"type": "string", "description": field.brief}
            continue
        props[name] = {"type": "string" if field.kind == "choice" else field.kind, "description": field.brief}
        if field.choices:
            props[name]["enum"] = list(field.choices)
    return props
