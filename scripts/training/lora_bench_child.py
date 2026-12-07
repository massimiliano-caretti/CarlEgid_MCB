"""
One backend of the end-to-end measurement (lora_backend_bench.py, I213 A6), run in a fresh process of the Python
that backend lives in. The model is loaded and adapted through the worker's own code (lora_worker._load: the same
QLoRA / LoRA setup, Unsloth's loader for unsloth), Liger through transformers' own integration (what the Trainer's
use_liger_kernel does), CarlEgid's chunked loss for carlegid, CarlEgid's kernels for carlegid_triton.

Every backend gets the same: base model, token batches (lora_bench_data.py), rank / alpha, no dropout, the seven
projections adapted, the LoRA A matrices re-initialised from the same seed per module NAME (so the curves are
comparable across loaders and peft versions), AdamW (or --optimizer's 8-bit one) at a constant learning rate, bf16 autocast, gradient
checkpointing (on every layer, or on all but the last --full-layers). Printed result (one JSON line): per-step losses and times, trained tokens/s over the measured
steps (after the warm-up ones), torch peak allocated / reserved memory. --compile (I213 A4, lora_compile.py): every
decoder layer compiled, the batches padded to --bucket widths (fixed shapes); --bucket alone pads an eager run the
same way, to tell the compiler's gain from the padding's cost.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))   # the engine package: lora_worker imports lora_ddp, which imports it
TARGETS = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]


def module_seed(name: str, seed: int) -> int:
    """A seed per LoRA module from its path inside the decoder (the loaders' prefixes stripped)."""
    tail = name[name.index("layers."):] if "layers." in name else name
    return (zlib.crc32(tail.encode()) + seed) % (2 ** 31)


def reinit_lora(model, seed: int, torch) -> int:          # pragma: no cover - needs a model
    count = 0
    for name, param in model.named_parameters():
        if "lora_A" in name and param.requires_grad:
            generator = torch.Generator().manual_seed(module_seed(name, seed))
            bound = 1.0 / param.shape[1] ** 0.5
            values = (torch.rand(param.shape, generator=generator) * 2 - 1) * bound
            with torch.no_grad():
                param.copy_(values.to(param.device, param.dtype))
            count += 1
        elif "lora_B" in name and param.requires_grad:
            with torch.no_grad():
                param.zero_()
    return count


def load(args, torch):                                    # pragma: no cover - needs a model
    sys.path.insert(0, str(HERE))
    from lora_worker import _load
    backend = args.backend
    plan = {"backend": "unsloth" if backend == "unsloth" else "peft", "dtype": "bf16", "seq_len": args.seq,
            "method": args.method, "lora_rank": args.rank, "lora_alpha": 2 * args.rank, "device": "cuda",
            "base_dtype": args.base_dtype}
    job = {"base_model": args.model, "seed": args.seed, "hyper": {"lora_dropout": args.dropout, "target_modules": TARGETS}}
    if args.quantization:                                          # FEAT-16: the QLoRA base's variant
        job["hyper"]["quantization"] = args.quantization
    model, _ = _load(job, plan, torch)
    if backend != "unsloth":
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    if backend == "liger":
        from transformers.integrations.liger import apply_liger_kernel
        apply_liger_kernel(model, None)
    if backend == "carlegid_triton":
        from carlegid_kernels.patch import apply
        args.applied = apply(model, None if args.kernels in ("", "kept") else args.kernels.split(","))
        print(json.dumps({"kernels": args.applied}), flush=True)
    if backend != "unsloth":
        from lora_recompute import keep_layers, offloaded_layers       # as the worker: the offload by layer
        args.full_layers = keep_layers(model, args.full_layers, None if args.offload_layers < 0 else args.offload_layers)
        args.offload_layers = offloaded_layers(model)
    if args.compile:                                       # I213 A4: after every patch, as the worker would
        from lora_compile import compile_layers
        args.compiled = compile_layers(model, torch, seq_len=args.seq, bucket=args.bucket)
    return model


def loss_of(args, model, inputs, torch):                  # pragma: no cover - needs a model
    if args.backend == "carlegid_triton" and {"cross_entropy", "varlen"} & set(args.applied):
        from carlegid_kernels.patch import causal_lm_loss
        return causal_lm_loss(model, inputs)
    if args.backend in ("carlegid", "carlegid_triton"):
        from lora_loss import causal_lm_loss
        return causal_lm_loss(model, inputs)
    return model(**inputs).loss


def make_optimizer(kind: str, params: list, lr: float, torch):
    """adamw: torch's AdamW; 8bit / paged_8bit: bitsandbytes' 8-bit AdamW (what the HF Trainer builds for the worker's
    adamw_bnb_8bit / paged_adamw_8bit), the same betas, eps and weight decay as torch's defaults."""
    if kind == "adamw":
        return torch.optim.AdamW(params, lr=lr)
    import bitsandbytes
    if kind == "8bit":
        return bitsandbytes.optim.AdamW8bit(params, lr=lr, weight_decay=1e-2)
    if kind == "paged_8bit":
        return bitsandbytes.optim.PagedAdamW8bit(params, lr=lr, weight_decay=1e-2)
    raise ValueError(f"optimizer {kind}: adamw, 8bit or paged_8bit")


def tensors(batch: list[dict], pad: int, torch, seq_len: int = 0, bucket: int = 0) -> dict:
    width = max(len(item["input_ids"]) for item in batch)
    if bucket:                                             # fixed shapes for the compiled layers (lora_compile.py)
        from lora_compile import bucket_width
        width = bucket_width(width, seq_len, bucket)
    return {"input_ids": torch.tensor([i["input_ids"] + [pad] * (width - len(i["input_ids"])) for i in batch]),
            "labels": torch.tensor([i["labels"] + [-100] * (width - len(i["labels"])) for i in batch]),
            "attention_mask": torch.tensor([[1] * len(i["input_ids"]) + [0] * (width - len(i["input_ids"]))
                                            for i in batch])}


def run(args) -> dict:                                     # pragma: no cover - needs a GPU and a model
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    if args.backend == "unsloth":
        import unsloth  # noqa: F401 - patches transformers first
    import torch
    sys.path.insert(0, str(HERE))
    torch.manual_seed(args.seed)
    data = json.loads(Path(args.data).read_text(encoding="utf-8"))
    model = load(args, torch)
    adapted = reinit_lora(model, args.seed, torch)
    model.train()
    optimizer = make_optimizer(args.optimizer, [p for p in model.parameters() if p.requires_grad], args.lr, torch)
    torch.cuda.synchronize()
    torch.cuda.reset_peak_memory_stats()
    losses, times, tokens = [], [], []
    for step, batch in enumerate(data["batches"][:args.warmup + args.steps]):
        inputs = {k: v.to("cuda") for k, v in tensors(batch, data["pad_id"], torch, args.seq, args.bucket).items()}
        torch.cuda.synchronize()
        started = time.perf_counter()
        with torch.autocast("cuda", dtype=torch.bfloat16):
            loss = loss_of(args, model, inputs, torch)
        loss.backward()
        torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad], 1.0)
        optimizer.step()
        optimizer.zero_grad(set_to_none=True)
        torch.cuda.synchronize()
        times.append(time.perf_counter() - started)
        losses.append(float(loss.detach()))
        tokens.append(int((inputs["labels"][..., 1:] != -100).sum()))
        if args.max_temp and step % 5 == 4 and _gpu_temp() >= args.max_temp:
            return {"backend": args.backend, "error": f"GPU at {_gpu_temp()} C: stopped (limit {args.max_temp})",
                    "losses": losses}
    measured = times[args.warmup:]
    ordered = sorted(measured)
    cache = sys.modules.get("carlegid_kernels.dequant_cache")      # the 16-bit weights kept in idle VRAM (MB)
    extra = {"dequant_cache": cache.stats()} if cache is not None and cache.CACHE.on else {}
    return {**extra, "backend": args.backend, "python": sys.executable, "adapted_modules": adapted,
            "losses": [round(x, 5) for x in losses], "step_times": [round(x, 4) for x in times],
            "step_s": round(ordered[len(ordered) // 2], 4),
            "tokens_per_s": round(sum(tokens[args.warmup:]) / sum(measured), 1),
            "trained_tokens": sum(tokens[args.warmup:]),
            "torch_peak_mb": round(torch.cuda.max_memory_allocated() / 2 ** 20),
            "torch_reserved_mb": round(torch.cuda.max_memory_reserved() / 2 ** 20),
            "versions": versions(), "first_step_s": round(times[0], 3), "full_layers": args.full_layers,
            "offload_layers": args.offload_layers, "dropout": args.dropout, "optimizer": args.optimizer,
            "compile": bool(args.compile), "compiled_layers": getattr(args, "compiled", 0), "bucket": args.bucket,
            "warmup_s": round(sum(times[:args.warmup]), 3), **_recompiles(torch),
            **({"quantization": args.quantization} if args.quantization else {})}


def _recompiles(torch) -> dict:
    """How many graphs the compiler built (one per bucketed width when the layers share their code)."""
    if "torch._dynamo" not in sys.modules:
        return {}
    from torch._dynamo.utils import counters
    return {"compiled_graphs": int(counters["stats"].get("unique_graphs", 0)),
            "graph_breaks": int(sum(counters["graph_break"].values()))}


def versions() -> dict:
    from importlib import metadata
    found = {}
    for name in ("torch", "transformers", "peft", "bitsandbytes", "triton", "liger_kernel", "unsloth", "unsloth_zoo"):
        try:
            found[name] = metadata.version(name.replace("_", "-"))
        except metadata.PackageNotFoundError:
            try:
                found[name] = metadata.version(name)
            except metadata.PackageNotFoundError:
                found[name] = None
    return found


def _gpu_temp() -> int:
    import subprocess
    out = subprocess.run(["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True, timeout=20).stdout
    return max(int(x) for x in out.split()) if out.strip() else 0


def main(argv=None) -> int:                                # pragma: no cover
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--backend", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--data", required=True)
    parser.add_argument("--method", default="qlora", choices=("qlora", "lora"))
    parser.add_argument("--seq", type=int, default=1024)
    parser.add_argument("--rank", type=int, default=16)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--lr", type=float, default=2e-4)
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--steps", type=int, default=25)
    parser.add_argument("--kernels", default="")
    parser.add_argument("--base-dtype", default="fp32", choices=("fp32", "compute"),
                        help="QLoRA: the non-quantized weights in fp32 (peft's preparation) or the compute dtype")
    parser.add_argument("--max-temp", type=int, default=0)
    parser.add_argument("--optimizer", default="adamw", choices=("adamw", "8bit", "paged_8bit"))
    parser.add_argument("--prepare", help="write the token batches to this file and exit")
    parser.add_argument("--batch", type=int, default=2)
    parser.add_argument("--dropout", type=float, default=0.0, help="LoRA dropout (the worker's default is 0.05)")
    parser.add_argument("--quantization", default="", help="QLoRA base: nf4_dq (default), nf4, fp4_dq, fp4, int8")
    parser.add_argument("--full-layers", type=int, default=0,
                        help="the last N decoder layers keep their activations (not recomputed in the backward)")
    parser.add_argument("--offload-layers", type=int, default=-1,
                        help="carlegid_triton: the inputs of the first N recomputed layers wait in RAM (-1: the "
                             "worker's rule for a plan without it, all but the last layer's when none is kept)")
    parser.add_argument("--compile", action="store_true", help="I213 A4: every decoder layer through torch.compile "
                        "(lora_compile.py); pads the batches to --bucket widths")
    parser.add_argument("--bucket", type=int, default=0, help="pad each batch to a multiple of this many tokens "
                        "(0: its longest row; --compile without it: lora_compile.BUCKET)")
    args = parser.parse_args(argv)
    if args.compile and not args.bucket:
        from lora_compile import BUCKET
        args.bucket = BUCKET
    if args.prepare:
        sys.path.insert(0, str(HERE))
        from lora_bench_data import prepare
        print(json.dumps(prepare(args.model, Path(args.prepare), args.seq, args.batch, args.warmup + args.steps)))
        return 0
    print(json.dumps(run(args)), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
