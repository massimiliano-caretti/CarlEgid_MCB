"""
GPU memory budget of a training or inference run, computed BEFORE the run (the free VRAM itself is measured by the
tool with nvidia-smi, never assumed).

Components (bytes, per GPU, no model / tensor parallelism):
  weights      parameters x bytes of their storage dtype (fp32 4, bf16 / fp16 2, int8 1, 4-bit 0.55 with the
               quantisation constants and the layers kept in 16 bits — the factor of scripts/training/train_lora.py)
  master       mixed precision with fp32 master weights ("amp"): the weights are fp32, activations 16-bit
  gradients    trainable parameters x bytes of the gradient dtype
  optimizer    Adam / AdamW 8 bytes per trainable parameter (two fp32 moments) + 4 during the foreach step, 8-bit
               Adam 2, SGD with momentum 4,
               Lion 4, plain SGD 0
  activations  transformers: Korthikanti et al. 2022 ("Reducing Activation Recomputation in Large Transformer
               Models"), per layer s*b*h*(34 + 5*a*s/h) bytes in 16 bits, generalised to any MLP width (3*s*b*h +
               4*s*b*i, x1.5 for gated MLPs such as SwiGLU) and to FlashAttention (no s^2 term); with full gradient
               checkpointing only each layer's input (2*s*b*h) plus ONE layer recomputed; other models: the
               activation elements per sample of engine/domains/science/mlresearch/architecture.py, x2 for the backward
  logits       b*s*vocab fp32, x2 with their gradient (training of a language model)
  kv_cache     inference: 2 * layers * b * s * kv_heads * head_dim * bytes
  overhead     CUDA context, cuBLAS workspaces and allocator fragmentation (900 MB, the value scripts/training/train_lora.py
               uses; the user can pass the one measured on their GPU)

fit_batch() finds the largest batch that fits a budget (the free VRAM measured x a usable share) and the gradient
accumulation that reaches the wanted effective batch; savings() computes what mixed precision, checkpointing,
accumulation, LoRA and QLoRA save against the plain fp32 run, each as a computed number.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, replace
from pathlib import Path

MB = 1024 * 1024
DTYPE_BYTES = {"fp32": 4.0, "float32": 4.0, "tf32": 4.0, "bf16": 2.0, "bfloat16": 2.0, "fp16": 2.0, "float16": 2.0,
               "int8": 1.0, "fp8": 1.0, "4bit": 0.55, "nf4": 0.55, "int4": 0.55}
OPTIMIZER_BYTES = {"adam": 8.0, "adamw": 8.0, "adam8bit": 2.0, "adamw8bit": 2.0, "sgd_momentum": 4.0, "lion": 4.0,
                   "sgd": 0.0, "none": 0.0}
DEFAULT_OVERHEAD_MB = 900
USABLE_SHARE = 0.90
LORA_MATRICES = 7                     # q, k, v, o, gate, up, down of every layer (dimensions ~ hidden)


class BudgetError(ValueError):
    """The description is not enough to compute the budget (the message says what is missing)."""


@dataclass
class ModelShape:
    params: float                     # total parameters
    layers: int = 0
    hidden: int = 0
    heads: int = 0
    kv_heads: int = 0
    vocab: int = 0
    intermediate: int = 0
    gated_mlp: bool = False
    kind: str = "transformer"         # transformer | generic
    activation_elements: float = 0.0  # generic models: activation elements of one sample (forward)
    name: str = ""

    hidden_for_kv: int = 0            # the head dimension when the model declares it (GGUF key_length)

    @property
    def head_dim(self) -> int:
        if self.hidden_for_kv:
            return self.hidden_for_kv
        return self.hidden // self.heads if self.heads else 0


def shape_from_config(config: dict, weight_bytes: int = 0, name: str = "") -> ModelShape:
    """A Hugging Face config.json (text_config of multimodal models merged) -> ModelShape."""
    text = {**config, **config["text_config"]} if isinstance(config.get("text_config"), dict) else config
    layers = int(text.get("num_hidden_layers") or text.get("n_layer") or text.get("num_layers") or 0)
    hidden = int(text.get("hidden_size") or text.get("n_embd") or text.get("d_model") or 0)
    heads = int(text.get("num_attention_heads") or text.get("n_head") or 0)
    kv_heads = int(text.get("num_key_value_heads") or heads)
    vocab = int(text.get("vocab_size") or 0)
    intermediate = int(text.get("intermediate_size") or text.get("n_inner") or text.get("ffn_dim") or 4 * hidden)
    gated = str(text.get("hidden_act") or text.get("activation_function") or "").lower() in ("silu", "swiglu", "geglu")
    if not layers or not hidden:
        raise BudgetError("config.json has no layer count / hidden size")
    params = 0.0
    if weight_bytes:
        dtype = str(text.get("torch_dtype") or config.get("torch_dtype") or "bfloat16").replace("torch.", "")
        params = weight_bytes / DTYPE_BYTES.get(dtype, 2.0)
    if not params:
        params = transformer_params(layers, hidden, heads, kv_heads, vocab, intermediate, gated,
                                    bool(text.get("tie_word_embeddings", True)))
    return ModelShape(params=params, layers=layers, hidden=hidden, heads=heads, kv_heads=kv_heads, vocab=vocab,
                      intermediate=intermediate, gated_mlp=gated, name=name)


def shape_from_folder(path: str | Path) -> ModelShape:
    """A local Hugging Face model folder (torch-free, engine/llm/activation_steering/model_files.py)."""
    from engine.llm.activation_steering.model_files import ModelFolderError, read_model_folder

    try:
        folder = read_model_folder(path)
    except ModelFolderError as exc:
        raise BudgetError(str(exc)) from None
    config = json.loads((Path(folder.path) / "config.json").read_text(encoding="utf-8"))
    return shape_from_config(config, folder.weight_bytes, Path(folder.path).name)


def shape_from_gguf(info: dict) -> ModelShape:
    """The header read by engine/domains/science/mlresearch/formats.read_gguf -> ModelShape (inference budgets of local models)."""
    meta = info.get("metadata") or {}
    arch = str(info.get("architecture") or meta.get("general.architecture") or "")

    def value(key: str) -> int:
        found = meta.get(f"{arch}.{key}")
        return int(found) if isinstance(found, (int, float)) else 0

    layers, hidden = value("block_count"), value("embedding_length")
    if not layers or not hidden:
        raise BudgetError("the GGUF header has no block_count / embedding_length")
    heads = value("attention.head_count")
    kv_heads = value("attention.head_count_kv") or heads
    shape = ModelShape(params=float(info.get("params") or 0), layers=layers, hidden=hidden, heads=heads,
                       kv_heads=kv_heads, vocab=int(info.get("vocab_size") or 0),
                       intermediate=value("feed_forward_length"), gated_mlp=True, name=str(info.get("name") or ""))
    key_length = value("attention.key_length")
    if key_length and heads:
        shape.hidden_for_kv = key_length                       # head dimension declared by the model
    return shape


def transformer_params(layers: int, hidden: int, heads: int, kv_heads: int, vocab: int, intermediate: int,
                       gated: bool = False, tied: bool = True) -> float:
    """Parameters of a decoder-only transformer (biases and norms included approximately)."""
    head_dim = hidden // heads if heads else hidden
    attention = hidden * hidden * 2 + 2 * hidden * (kv_heads or heads or 1) * head_dim
    mlp = (3 if gated else 2) * hidden * intermediate
    norms = 4 * hidden
    embeddings = vocab * hidden * (1 if tied else 2)
    return float(layers * (attention + mlp + norms) + embeddings + hidden)


# --------------------------------------------------------------------------- #
# Estimate
# --------------------------------------------------------------------------- #

@dataclass
class Setup:
    mode: str = "train"               # train | lora | qlora | inference
    dtype: str = "bf16"               # weights / activations dtype of the run
    mixed_precision: bool = False     # fp32 master weights + 16-bit activations (torch.autocast / AMP)
    optimizer: str = "adamw"
    batch: int = 1
    seq_len: int = 0                  # tokens per sample (transformers)
    checkpointing: bool = False       # full gradient (activation) checkpointing
    flash_attention: bool = True      # no s^2 attention scores kept (SDPA / FlashAttention)
    lora_rank: int = 16
    trainable_share: float = 1.0      # full training of a part of the model (0..1)
    overhead_mb: float = DEFAULT_OVERHEAD_MB
    language_model: bool = True       # logits over the vocabulary
    weights_mb: float = 0.0           # measured size of the (quantised) weights, e.g. a GGUF file: replaces the dtype


def _activation_bytes(model: ModelShape, setup: Setup, act_bytes: float) -> float:
    b, s = setup.batch, max(1, setup.seq_len)
    if model.kind != "transformer" or not model.layers:
        if not model.activation_elements:
            return 0.0
        forward = model.activation_elements * b * act_bytes
        return forward if setup.mode == "inference" else forward * 2          # saved for the backward
    h, a, L = model.hidden, max(1, model.heads), model.layers
    i = model.intermediate or 4 * h
    scale = act_bytes / 2.0                                                   # the formula counts 16-bit tensors
    attention = 11 * s * b * h + (0 if setup.flash_attention else 5 * a * s * s * b)
    mlp = 3 * s * b * h + 4 * s * b * i * (1.5 if model.gated_mlp else 1.0)
    per_layer = (attention + mlp + 4 * s * b * h) * scale
    if setup.mode == "inference":
        return per_layer            # one layer alive at a time; the whole prompt at once (runtimes chunk it: an upper bound)
    if setup.checkpointing:
        return L * 2 * s * b * h * scale + per_layer                         # layer inputs + one recomputed layer
    return L * per_layer


def estimate(model: ModelShape, setup: Setup) -> dict:
    """Peak memory breakdown in MB (and the formulas used)."""
    if model.params <= 0:
        raise BudgetError("the parameter count is unknown: give params, a model folder or an architecture")
    if setup.mode not in ("train", "lora", "qlora", "inference"):
        raise BudgetError("mode: train, lora, qlora or inference")
    if setup.batch < 1:
        raise BudgetError("batch must be at least 1")
    dtype = setup.dtype.lower()
    if dtype not in DTYPE_BYTES:
        raise BudgetError(f"unknown dtype {setup.dtype!r}: one of {', '.join(sorted(DTYPE_BYTES))}")
    optimizer = setup.optimizer.lower().replace("-", "").replace("_", "")
    optimizer = {"sgdmomentum": "sgd_momentum"}.get(optimizer, optimizer)
    if optimizer not in OPTIMIZER_BYTES:
        raise BudgetError(f"unknown optimizer {setup.optimizer!r}: one of {', '.join(OPTIMIZER_BYTES)}")
    P = model.params
    parts: dict[str, float] = {}
    act_bytes = 2.0 if setup.mixed_precision else min(4.0, DTYPE_BYTES[dtype] if DTYPE_BYTES[dtype] >= 2 else 2.0)
    if setup.mode == "qlora":
        parts["weights"] = P * DTYPE_BYTES["4bit"]
    elif setup.mixed_precision and setup.mode == "train":
        parts["weights"] = P * 4.0                                            # fp32 master weights
    else:
        parts["weights"] = P * DTYPE_BYTES[dtype]
    if setup.weights_mb > 0 and setup.mode != "train":
        parts["weights"] = setup.weights_mb * MB
    if setup.mode in ("lora", "qlora"):
        if not (model.hidden and model.layers):
            raise BudgetError("LoRA needs the hidden size and the layer count")
        trainable = setup.lora_rank * model.hidden * 2 * LORA_MATRICES * model.layers
        parts["adapter_weights"] = trainable * 4.0
        grad_bytes = 4.0
    elif setup.mode == "train":
        trainable = P * max(0.0, min(1.0, setup.trainable_share))
        grad_bytes = 4.0 if setup.mixed_precision else DTYPE_BYTES[dtype]
    else:
        trainable, grad_bytes = 0.0, 0.0
    if trainable:
        parts["gradients"] = trainable * grad_bytes
        parts["optimizer"] = trainable * OPTIMIZER_BYTES[optimizer]
        if optimizer in ("adam", "adamw"):
            # PyTorch's multi-tensor (foreach) Adam step allocates about one fp32 copy of the trainable parameters
            # while it runs (measured: tests/unit/domains/science/mlresearch/test_mlresearch_engine.py MEASURED_TOY)
            parts["optimizer_step_peak"] = trainable * 4.0
    parts["activations"] = _activation_bytes(model, setup, act_bytes)
    if model.kind == "transformer" and setup.language_model and model.vocab and setup.seq_len:
        if setup.mode == "inference":
            parts["logits"] = setup.batch * model.vocab * 4.0                 # the next token's logits only
        else:
            parts["logits"] = setup.batch * setup.seq_len * model.vocab * 4.0 * 2
    if setup.mode == "inference" and model.kind == "transformer" and model.layers and setup.seq_len:
        kv_heads = model.kv_heads or model.heads
        parts["kv_cache"] = (2 * model.layers * setup.batch * setup.seq_len * kv_heads * model.head_dim
                             * DTYPE_BYTES[dtype if dtype not in ("4bit", "nf4", "int4") else "fp16"])
    breakdown = {key: round(value / MB, 1) for key, value in parts.items()}
    breakdown["overhead"] = float(setup.overhead_mb)
    total = sum(breakdown.values())
    return {"model": model.name or f"{P / 1e6:.1f}M parameters", "params": P, "trainable_params": trainable,
            "setup": asdict(setup), "breakdown_mb": breakdown, "total_mb": round(total, 1),
            "method": ("Korthikanti et al. 2022 activations (transformers) or the architecture's activation "
                       "elements; optimizer bytes per trainable parameter; overhead as given")}


def fit_batch(model: ModelShape, setup: Setup, budget_mb: float, effective_batch: int = 0,
              max_batch: int = 4096) -> dict:
    """The largest batch whose estimate fits budget_mb, and the accumulation steps to the effective batch."""
    if budget_mb <= 0:
        raise BudgetError("no memory budget (free VRAM not measured?)")
    best = 0
    low, high = 1, max_batch
    if estimate(model, replace(setup, batch=1))["total_mb"] > budget_mb:
        smallest = estimate(model, replace(setup, batch=1))["total_mb"]
        return {"fits": False, "batch": 0, "needed_mb_at_batch_1": smallest, "budget_mb": round(budget_mb, 1)}
    while low <= high:                                                        # the estimate grows with the batch
        middle = (low + high) // 2
        if estimate(model, replace(setup, batch=middle))["total_mb"] <= budget_mb:
            best, low = middle, middle + 1
        else:
            high = middle - 1
    result = {"fits": True, "batch": best, "budget_mb": round(budget_mb, 1),
              "estimate_mb": estimate(model, replace(setup, batch=best))["total_mb"]}
    if effective_batch:
        result["gradient_accumulation"] = max(1, math.ceil(effective_batch / best))
        result["effective_batch"] = best * result["gradient_accumulation"]
    return result


def savings(model: ModelShape, setup: Setup) -> list[dict]:
    """Memory of the plain fp32 run and of each technique (alone, then combined), with the saving in MB and %."""
    base = replace(setup, mode="train", dtype="fp32", mixed_precision=False, checkpointing=False)
    variants = [("plain fp32 training", base),
                ("mixed precision (AMP, fp32 master weights, bf16 activations)", replace(base, mixed_precision=True)),
                ("pure bf16 weights and activations", replace(base, dtype="bf16")),
                ("gradient checkpointing", replace(base, checkpointing=True)),
                ("8-bit Adam", replace(base, optimizer="adamw8bit"))]
    if setup.batch > 1:
        micro = max(1, setup.batch // 4)
        variants.append((f"gradient accumulation: micro-batch {micro} x {math.ceil(setup.batch / micro)} steps",
                         replace(base, batch=micro)))
    if model.kind == "transformer" and model.hidden and model.layers:
        variants += [(f"LoRA rank {setup.lora_rank} (bf16 base)", replace(base, mode="lora", dtype="bf16")),
                     (f"QLoRA rank {setup.lora_rank} (4-bit base)", replace(base, mode="qlora", dtype="bf16")),
                     ("QLoRA + checkpointing", replace(base, mode="qlora", dtype="bf16", checkpointing=True))]
    variants.append(("bf16 + checkpointing + 8-bit Adam",
                     replace(base, dtype="bf16", checkpointing=True, optimizer="adamw8bit")))
    rows = []
    reference = estimate(model, base)["total_mb"]
    for label, variant in variants:
        total = estimate(model, variant)["total_mb"]
        rows.append({"technique": label, "total_mb": total, "saving_mb": round(reference - total, 1),
                     "saving_percent": round(100 * (reference - total) / reference, 1) if reference else 0.0})
    return rows
