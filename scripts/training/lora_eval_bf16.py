"""
INF-9: a QLoRA run's last evaluation made again in bf16 (mlresearch.training_eval_bf16: auto, the default).

A QLoRA run trains and evaluates its adapter on the NF4 base, but what gets served is the adapter on the unquantised
base (merged, then exported to GGUF): NF4 alone costs a 1.7B model a KL divergence of 0.141 from bf16, so the NF4
validation loss is not the quality of the exported model. With auto, after the adapter is saved, the run frees the
NF4 model and evaluates the same validation set, with the same trainer and collator, on the bf16 base plus the saved
adapter, when the bf16 weights and one evaluation batch fit both in the free VRAM and in the run's planned budget.
metrics/eval.json then holds the bf16 metrics with "eval_precision": "bf16" and the NF4 loss as "quantised_eval_loss"
("quantised_precision" beside it: nf4, or FEAT-16's fp4 / int8); when it does not fit (or fails) it keeps the NF4
metrics with "eval_precision": "nf4" and the reason in "eval_bf16",
which names the exported GGUF as the reference. Every run's eval.json says its precision.

Not for a run on several GPUs, a vision model or a full fine-tuning (no NF4 base there): skipped() says why. The
exported GGUF is the other exact reference: the keep gate (keep_gate.py) scores the tuned model on the bf16 base
(holdout) and as its exported Ollama model (run_eval), never on NF4. Nothing here can fail a run: the adapter is
already saved, and any error keeps the NF4 metrics with the reason.
"""

from __future__ import annotations

import gc
from pathlib import Path
from typing import Any

MB = 1024 * 1024
OVERHEAD_MB = 600                       # CUDA context and allocator slack beside the weights (model_files.py)
REFERENCE = "the exported GGUF is the reference"
LOGIT_BYTES = 6                         # a bf16 logit and its fp32 copy in the loss, per token and vocabulary entry


def precision(plan: dict, hyper: dict | None = None) -> str:
    """The precision the training's own evaluation ran in: the QLoRA base's (nf4, fp4 or int8), else the dtype."""
    if plan.get("method") != "qlora":
        return str(plan.get("dtype") or "fp32")
    return str((hyper or {}).get("quantization") or "nf4").partition("_")[0]     # FEAT-16's nf4_dq -> nf4


def wanted(plan: dict, distributed: bool, full: bool, vision: bool) -> bool:
    """The bf16 pass runs: auto, a QLoRA run on one CUDA GPU that computes in bf16, a text model, an adapter."""
    return (plan.get("eval_bf16") == "auto" and plan.get("method") == "qlora" and plan.get("device") == "cuda"
            and plan.get("dtype") == "bf16" and not (distributed or full or vision))


def skipped(plan: dict, distributed: bool, full: bool, vision: bool) -> str:
    """Why a QLoRA run's evaluation stays NF4 without a bf16 pass ("" = not a QLoRA run, or the pass is wanted)."""
    if plan.get("method") != "qlora" or wanted(plan, distributed, full, vision):
        return ""
    why = ("mlresearch.training_eval_bf16 is off" if plan.get("eval_bf16") != "auto" else
           "not on one CUDA GPU" if plan.get("device") != "cuda" or distributed else
           "the GPU computes in fp16, not bf16" if plan.get("dtype") != "bf16" else
           "a vision model" if vision else "a full fine-tuning")
    return f"not run: {why}; {REFERENCE}"


def need_mb(base_model: str | Path, plan: dict, chunked: bool, vocab: int) -> int:
    """VRAM of the bf16 evaluation: the bf16 weights, one batch's logits (none with the chunked loss), the overhead."""
    folder = Path(base_model)
    weights = sum(f.stat().st_size for f in folder.glob("*.safetensors"))
    try:
        import json
        dtype = str(json.loads((folder / "config.json").read_text(encoding="utf-8")).get("torch_dtype") or "")
    except (OSError, ValueError):
        dtype = ""
    if dtype in ("float32", "torch.float32"):
        weights //= 2                                          # loaded as bf16
    tokens = int(plan.get("batch_size") or 1) * int(plan.get("seq_len") or 0)
    logits = 0 if chunked else tokens * int(vocab or 0) * LOGIT_BYTES
    return int((weights + logits) / MB) + OVERHEAD_MB


def room_mb(plan: dict, free_mb: int) -> int:
    """What the evaluation may use: the free VRAM, capped by the run's planned budget (the chat model's room)."""
    budget = int(plan.get("budget_mb") or 0)
    return min(free_mb, budget) if budget else free_mb


def release(trainer: Any, torch: Any) -> None:
    """Drops the trainer's references to the NF4 model and its optimizer (the caller drops its own first)."""
    accelerator = getattr(trainer, "accelerator", None)
    if accelerator is not None:
        accelerator.free_memory()
    for name in ("model", "model_wrapped", "optimizer", "lr_scheduler"):
        if hasattr(trainer, name):
            setattr(trainer, name, None)
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


def merged(quantised: dict, bf16: dict | None, note: str = "") -> dict:
    """eval.json: the bf16 metrics with the quantised base's loss beside them, or the quantised metrics (their
    eval_precision kept, nf4 when absent) and why bf16 was not used."""
    if bf16 is not None:
        return {**bf16, "eval_precision": "bf16", "quantised_eval_loss": quantised.get("eval_loss"),
                "quantised_precision": quantised.get("eval_precision") or "nf4"}
    return {**{k: v for k, v in quantised.items() if k != "eval_bf16"},
            "eval_precision": quantised.get("eval_precision") or "nf4", **({"eval_bf16": note} if note else {})}


def evaluate(make_trainer: Any, base_model: str, adapter_dir: Path, torch: Any) -> dict:   # pragma: no cover - GPU
    """The validation metrics of the saved adapter on the bf16 base (make_trainer(model) -> a trainer)."""
    from peft import PeftModel
    from transformers import AutoModelForCausalLM

    base = AutoModelForCausalLM.from_pretrained(base_model, dtype=torch.bfloat16, device_map={"": 0},
                                                local_files_only=True)
    model = PeftModel.from_pretrained(base, str(adapter_dir), is_trainable=False)
    model.eval()
    try:
        return make_trainer(model).evaluate()
    finally:
        del model, base
        gc.collect()
        torch.cuda.empty_cache()


def run(plan: dict, nf4: dict, make_trainer: Any, base_model: str, adapter_dir: Path, chunked: bool, vocab: int,
        torch: Any) -> dict:                                     # pragma: no cover - GPU
    """eval.json after the bf16 pass (the NF4 model already released): bf16 when it fits and runs, else NF4."""
    try:
        need = need_mb(base_model, plan, chunked, vocab)
        room = room_mb(plan, int(torch.cuda.mem_get_info()[0] / MB))
        if need > room:
            return merged(nf4, None, f"not run: bf16 needs about {need} MB, {room} MB usable; {REFERENCE}")
        return merged(nf4, evaluate(make_trainer, base_model, adapter_dir, torch))
    except Exception as exc:                                    # torch's OutOfMemoryError too: never fails the run
        gc.collect()
        torch.cuda.empty_cache()
        return merged(nf4, None, failed_note(exc))


def failed_note(exc: BaseException) -> str:
    first = (str(exc).splitlines() or [type(exc).__name__])[0][:200]
    return f"failed: {first}; {REFERENCE}"
