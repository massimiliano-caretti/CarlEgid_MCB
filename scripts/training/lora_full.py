"""
FEAT-14: full fine-tuning (hyper "full_finetune": every weight trained; with "layers", every weight of the chosen
decoder layers only, the embeddings and the head frozen), planned beside LoRA by lora_fit.apply and run by
lora_worker.py. Planning is pure arithmetic (no torch); the last two helpers run in the training Python.

  candidates(accelerator, bnb, dtype, optimizer)   the precisions tried, most precise first: fp32 master weights with
                        AdamW (16 bytes per trained parameter), fp32 with paged 8-bit AdamW (10), bf16 weights with
                        8-bit AdamW (6) or with AdamW (8); fp16 compute keeps fp32 weights (pure fp16 weights do not
                        train); an optimizer the owner chose is kept and only the precision varies
  estimate_mb(...)      the peak VRAM: weights, the trained share's gradients and optimizer state, the checkpointed
                        activations, one recomputed layer, the logits (lora_memory's terms)
  trained_share(model, layers)   the share of the parameters trained
  adjust(plan, hyper, model, wanted, packages)   a LoRA plan made a full plan: method "full", the window, batch and
                        precision that fit, the learning rate of full fine-tuning (1e-5; DPO / KTO 1e-6) unless given,
                        the Trainer's own path (Unsloth's loader and CarlEgid's QLoRA kernels are LoRA-only); refused
                        with the reason when nothing fits
  disk_mb(model, precision, optim, share, keep)  checkpoints (weights + optimizer state) and the saved 16-bit model
  -- in the training Python --
  freeze_to_layers(model, layers)   only the chosen decoder layers keep requires_grad
  add_reference(items, model, collate, logps, torch, batch)   DPO / KTO: the frozen start's log-probabilities of every
                        answer, computed once before training (no second copy of the model in memory: the losses read
                        inputs["reference"] instead of switching an adapter off)
"""

from __future__ import annotations

import math
import re
from typing import Any

from lora_memory import CUDA_OVERHEAD_MB, MB, layer_working_bytes, layers_without_recompute, logits_bytes

FULL = "full"
WINDOWS = (8192, 4096, 3072, 2048, 1536, 1024, 768, 512)   # train_lora.SEQ_CANDIDATES (a test keeps them equal)
BATCHES = (8, 4, 2, 1)                                     # train_lora.BATCH_CANDIDATES
MIN_SEQ = 512
EFFECTIVE_BATCH = 16
LEARNING_RATE, PREFERENCE_RATE = 1e-5, 1e-6
KEEP = 2                                                   # the checkpoints kept by default (run limits)
LORA_ONLY = ("use_dora", "use_rslora", "loftq")            # adapter options that mean nothing without an adapter
PAIRED = ("dpo", "orpo", "simpo")                          # two sequences per example in one forward pass
GROUP = 4                                                  # FEAT-11 GRPO: lora_grpo.GENERATIONS answers per prompt
REFERENCE = ("dpo", "kto")                                 # the frozen start's log-probabilities are needed
PROMPTS_PER_STEP = 4                                       # lora_grpo.PROMPTS_PER_STEP


def sequences_of(objective: str) -> int:
    """The sequences of one example in a forward pass: a pair (DPO, ORPO), a group of answers (GRPO), else one."""
    return GROUP if objective == "grpo" else 2 if objective in PAIRED else 1


_LAYER = re.compile(r"(?:^|\.)layers\.(\d+)\.")


def optimizer_bytes(optim: str, weight_bytes: int) -> float:
    """Optimizer state per trained parameter."""
    if optim in ("adamw_bnb_8bit", "paged_adamw_8bit"):
        return 2.0
    if optim == "paged_adamw_32bit":
        return 8.0
    if optim == "adafactor":
        return 0.1                                         # factored second moments, no first moment
    if optim == "sgd":
        return 0.0                                         # the Trainer's SGD has no momentum
    return 2.0 * weight_bytes                              # AdamW: two moments in the parameters' dtype


def candidates(accelerator: str, bnb: bool, dtype: str, optimizer: str = "") -> list[tuple[str, str]]:
    """(weights precision, optimizer) to try, most precise first."""
    adamw = "adamw_torch_fused" if accelerator == "cuda" else "adamw_torch"
    eight = "paged_adamw_8bit" if accelerator == "cuda" and bnb else ""
    pure = dtype == "bf16"                                 # bf16 weights train; fp16 weights do not
    if optimizer and optimizer != "default":
        return [("fp32", optimizer)] + ([("bf16", optimizer)] if pure else [])
    rows = [("fp32", adamw)] + ([("fp32", eight)] if eight else [])
    if pure:
        rows.append(("bf16", eight or adamw))
    return rows


def trained_share(model: Any, layers: list[int] | None) -> float:
    """The share of the parameters trained: all, or the chosen decoder layers' (embeddings and head frozen)."""
    if not layers:
        return 1.0
    params = model.params_b * 1e9
    decoder = max(0.0, params - model.vocab * model.hidden)          # one embedding matrix out (an upper bound)
    chosen = len([layer for layer in layers if layer < model.n_layers])
    return min(1.0, decoder * chosen / max(1, model.n_layers) / max(1.0, params))


def estimate_mb(model: Any, precision: str, optim: str, seq_len: int, batch: int, chunked: bool, share: float = 1.0,
                full_layers: int = 0) -> int:
    params = model.params_b * 1e9
    weight = 4 if precision == "fp32" else 2
    trained = params * share
    weights = params * weight
    gradients = trained * weight
    state = trained * optimizer_bytes(optim, weight)
    cast = (params / max(1, model.n_layers) + model.vocab * model.hidden) * 2 if precision == "fp32" else 0
    tokens = seq_len * batch
    activations = tokens * model.hidden * model.n_layers * 2 * 2      # checkpointed layer inputs (bf16) x2 margin
    working = layer_working_bytes(model, tokens) * (1 + max(0, min(full_layers, model.n_layers)))
    logits = logits_bytes(tokens, model.hidden, model.vocab, chunked)
    return int((weights + gradients + state + cast + activations + working + logits) / MB) + CUDA_OVERHEAD_MB


def disk_mb(model: Any, precision: str, optim: str, share: float = 1.0, keep: int = KEEP) -> int:
    """The checkpoints kept (weights + optimizer state + trainer files), the saved 16-bit model and a 4-bit GGUF."""
    params = model.params_b * 1e9
    weight = 4 if precision == "fp32" else 2
    checkpoint = params * weight + params * share * optimizer_bytes(optim, weight) + 50 * MB
    outputs = params * (2.0 + 2.0 + 0.6)                             # the model, its f16 GGUF, a 4-bit one
    return int((max(1, keep) * checkpoint + outputs) / MB)


def _windows(model: Any, wanted: int) -> list[int]:
    covering = min([size for size in WINDOWS if size >= wanted] or [max(WINDOWS)])
    covering = min(covering, max(model.context_length, MIN_SEQ))
    return sorted({min(size, covering) for size in WINDOWS if size <= covering} | {covering}, reverse=True)


def _choice(plan: Any, hyper: dict, model: Any, wanted: int, packages: dict, share: float):
    """(precision, optimizer, seq, batch, need) of the most precise setting that fits, or None."""
    objective = hyper.get("objective") or "sft"
    sequences = sequences_of(objective)
    rows = candidates(plan.device, bool(packages.get("bitsandbytes")), plan.dtype, hyper.get("optimizer", ""))
    for index, (precision, optim) in enumerate(rows):
        last = index == len(rows) - 1
        for seq in _windows(model, wanted):
            if not last and seq < min(1024, wanted):
                break                                      # a tiny window: a lighter precision first
            for batch in BATCHES:
                need = estimate_mb(model, precision, optim, seq, batch * sequences, plan.chunked_loss, share)
                if need <= plan.budget_mb:
                    return precision, optim, seq, batch, need
    return None


def adjust(plan: Any, hyper: dict, model: Any, wanted: int, packages: dict | None = None) -> None:
    """The plan made a full fine-tuning plan (plan.full_precision: fp32 | bf16), or refused with the reason."""
    packages = packages or {}
    objective = hyper.get("objective") or "sft"
    if not plan.ok:
        if plan.reason.startswith("not enough VRAM"):
            plan.reason = "not enough VRAM for full fine-tuning (LoRA does not fit either): use a smaller base model"
        return
    share = trained_share(model, hyper.get("layers"))
    notes = list(getattr(plan, "notes", []))
    if plan.backend in ("unsloth", "carlegid_triton"):
        notes.append(f"full fine-tuning: backend {plan.backend} is LoRA-only, CarlEgid's own path is used")
        plan.backend, plan.kernels, plan.base_dtype = "carlegid", [], ""
    if plan.device == "cpu":
        precision, optim = "fp32", hyper.get("optimizer") or "adamw_torch"
        optim = "adamw_torch" if optim == "default" else optim
        need = estimate_mb(model, precision, optim, plan.seq_len, plan.batch_size, plan.chunked_loss, share)
        if need > plan.budget_mb:
            plan.ok, plan.reason = False, (f"full fine-tuning on the CPU needs about {need} MB of RAM, "
                                           f"{plan.budget_mb} MB here")
            return
        seq, batch = plan.seq_len, plan.batch_size
    else:
        found = _choice(plan, hyper, model, wanted, packages, share)
        if found is None:
            smallest = estimate_mb(model, "bf16" if plan.dtype == "bf16" else "fp32", "paged_adamw_8bit", MIN_SEQ, 1,
                                   plan.chunked_loss, share)
            plan.ok = False
            plan.reason = (f"not enough VRAM for full fine-tuning: even {MIN_SEQ} tokens with the lightest optimizer "
                           f"need about {smallest} MB, {plan.budget_mb} MB usable; use LoRA, fewer layers (layers) or "
                           "a smaller base model")
            return
        precision, optim, seq, batch, need = found
    plan.method, plan.full_precision, plan.optim = FULL, precision, optim
    plan.seq_len, plan.batch_size, plan.estimated_mb = seq, batch, need
    if "gradient_accumulation" not in hyper:
        per_step = PROMPTS_PER_STEP if objective == "grpo" else EFFECTIVE_BATCH / sequences_of(objective)
        plan.grad_accum = max(1, math.ceil(per_step / batch))
    if "learning_rate" not in hyper:
        plan.learning_rate = PREFERENCE_RATE if objective in (*REFERENCE, "grpo") else LEARNING_RATE
    if plan.recompute == "auto":
        sequences = sequences_of(objective)
        plan.full_layers = layers_without_recompute(model, seq, batch * sequences, need, plan.budget_mb)
    plan.estimated_disk_mb = disk_mb(model, precision, optim, share)
    trained = f"{share * 100:.0f}% of the weights (the chosen layers)" if share < 1 else "every weight"
    notes.append(f"full fine-tuning: {trained}, {precision} weights, optimizer {optim}; the model is saved whole "
                 "(no adapter) and exported without a merge")
    if precision == "bf16":
        notes.append("bf16 weights: the fp32 copy did not fit, updates much smaller than a weight can round away "
                     "(a learning rate of 1e-5 or more keeps them)")
    if objective in REFERENCE:
        notes.append("the reference log-probabilities are computed once before training (no second copy)")
    if objective == "grpo":
        notes.append("GRPO without an adapter has no reference to keep close to: trained without the KL term")
    if seq < wanted:
        notes.append(f"{seq} tokens per example: longer examples are cut (full fine-tuning needs more memory)")
    plan.notes = notes


# ----------------------------------------------------------------------------------------- in the training Python

def layer_of(name: str) -> int | None:
    found = _LAYER.search(name)
    return int(found.group(1)) if found else None


def freeze_to_layers(model: Any, layers: list[int] | None) -> int:
    """Only the chosen decoder layers' parameters train (all of them without layers); the count trained."""
    chosen = set(layers or ())
    trained = 0
    for name, parameter in model.named_parameters():
        keep = not chosen or layer_of(name) in chosen
        parameter.requires_grad_(keep)
        trained += parameter.numel() if keep else 0
    return trained


def add_reference(items: list[dict], model: Any, collate: Any, logps: Any, torch: Any, batch: int,
                  paired: bool, compute: Any = None) -> None:
    """Each item gets "reference": the frozen start's answer log-probabilities ([chosen, rejected] for a pair),
    under the training's own autocast (compute: its dtype on a GPU)."""
    if not items:
        return
    device = next(model.parameters()).device
    compute = compute or torch.bfloat16
    was_training = model.training
    model.eval()
    try:
        for start in range(0, len(items), max(1, batch)):
            chunk = items[start:start + max(1, batch)]
            inputs = {key: value.to(device) for key, value in collate(chunk).items()}
            with torch.no_grad(), torch.autocast(device_type=device.type, dtype=compute, enabled=device.type != "cpu"):
                values = logps(model, inputs, torch).float().cpu().tolist()
            for index, item in enumerate(chunk):
                item["reference"] = [values[index], values[index + len(chunk)]] if paired else values[index]
    finally:
        model.train(was_training)


def load(job: dict, plan: dict, torch: Any) -> tuple[Any, Any]:   # pragma: no cover - a model
    """(the whole model, its tokenizer): fp32 master weights (the compute in bf16 / fp16 through the Trainer's
    autocast) or bf16 weights, gradient checkpointing, only the chosen layers trainable when layers is given."""
    from lora_worker import remote_code_kwargs
    from transformers import AutoModelForCausalLM, AutoTokenizer

    hyper = job.get("hyper") or {}
    trust = remote_code_kwargs(job)                        # UNS-23: only with the owner's approval
    tokenizer = AutoTokenizer.from_pretrained(job["base_model"], local_files_only=True, **trust)
    dtype = torch.float32 if plan.get("full_precision", "fp32") == "fp32" else torch.bfloat16
    kwargs: dict[str, Any] = {"dtype": dtype, "local_files_only": True, **trust}
    if plan["device"] in ("cuda", "xpu"):
        from lora_ddp import device_index                          # FEAT-17: this process's GPU under DDP
        kwargs["device_map"] = {"": device_index() if plan["device"] == "cuda" else "xpu:0"}
    model = AutoModelForCausalLM.from_pretrained(job["base_model"], **kwargs)
    if plan["device"] == "mps":
        model = model.to("mps")
    trained = freeze_to_layers(model, hyper.get("layers"))
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    if hyper.get("layers"):
        model.enable_input_require_grads()                 # frozen embeddings: the checkpointed layers still learn
    total = sum(parameter.numel() for parameter in model.parameters())
    print(f"full fine-tuning: {trained:,} of {total:,} parameters trained ({100 * trained / max(1, total):.1f}%), "
          f"{plan.get('full_precision', 'fp32')} weights", flush=True)
    return model, tokenizer


def save(model: Any, tokenizer: Any, folder: Any, base_model: str, torch: Any) -> None:   # pragma: no cover - a model
    """The trained model whole, in the dtype the base was published in (safetensors), copied to the CPU tensor by
    tensor (no second copy on the GPU while the optimizer state is still there)."""
    import json
    from pathlib import Path

    try:
        config = json.loads((Path(base_model) / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        config = {}
    dtype = saved_dtype(config, torch)
    state = {name: tensor.detach().to("cpu", dtype) for name, tensor in model.state_dict().items()}
    import transformers

    newer = int(transformers.__version__.split(".")[0]) >= 5          # transformers 5 renamed torch_dtype to dtype
    setattr(model.config, "dtype" if newer else "torch_dtype", dtype)
    model.save_pretrained(str(folder), state_dict=state, safe_serialization=True)
    tokenizer.save_pretrained(str(folder))


def saved_dtype(config: dict, torch: Any) -> Any:
    """The dtype the base model was published in (its config.json), bf16 when it says nothing."""
    name = str(config.get("torch_dtype") or config.get("dtype") or "bfloat16")
    return {"float16": torch.float16, "float32": torch.float32}.get(name, torch.bfloat16)


__all__ = ["FULL", "add_reference", "adjust", "candidates", "disk_mb", "estimate_mb", "freeze_to_layers", "load",
           "optimizer_bytes", "save", "saved_dtype", "trained_share"]
