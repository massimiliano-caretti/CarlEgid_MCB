"""
Measures what the fine-tuning options of I213 save (A1 chunked loss, A2 selective recomputation, A3 packing) on a
RANDOM-weight model built from a config shape (nothing downloaded): each variant in a fresh process, a few LoRA
training steps, then the peak memory (CUDA: max_memory_allocated; CPU: the process's peak RSS) and the trained
tokens per second. Run it in the training Python:

    ~/miniforge3/bin/python scripts/training/lora_memory_bench.py --device cpu --shape qwen0.5b --tokens 2048
    ~/miniforge3/bin/python scripts/training/lora_memory_bench.py --device cuda --shape qwen3-1.7b --tokens 4096

On CUDA it refuses to start with less than --min-free-mb free (the chat model may hold the GPU) and every variant
is capped by --timeout seconds; the whole run stays well under 15 minutes with the defaults. Results print as one
JSON line per variant and, with --out, go to a JSON file. Every row also carries the planner's own estimate for the
same step (lora_memory.estimate_mb over the step's token positions, padding included): estimate_mb with the CUDA
overhead the planner adds, estimate_allocated_mb without it (what max_memory_allocated can be compared with).
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SHAPES = {   # hidden, layers, heads, kv heads, intermediate, vocab (the shapes of public base models)
    "tiny": (256, 2, 4, 2, 512, 32000),
    "qwen0.5b": (896, 24, 14, 2, 4864, 151936),
    "qwen1.5b": (1536, 28, 12, 2, 8960, 151936),
    "qwen3-1.7b": (2048, 28, 16, 8, 6144, 151936),
}
QWEN3 = {"qwen3-1.7b": {"head_dim": 128, "tie_word_embeddings": True}}   # Qwen3Config: q / k norms, tied head
RANK = 16
VARIANTS = {
    "full_loss": {"chunked": False, "packed": False, "full_layers": 0},
    "chunked_loss": {"chunked": True, "packed": False, "full_layers": 0},
    "chunked_packed": {"chunked": True, "packed": True, "full_layers": 0},
    "chunked_keep_half": {"chunked": True, "packed": False, "full_layers": -1},     # -1 = half the layers kept
}


def child(args: argparse.Namespace) -> dict:                       # pragma: no cover - needs torch
    import torch
    import transformers
    from peft import LoraConfig, get_peft_model

    sys.path.insert(0, str(HERE))
    from lora_loss import causal_lm_loss
    from lora_packing import flatten
    from lora_recompute import selective_recompute

    variant = VARIANTS[args.variant]
    vocab = SHAPES[args.shape][5]
    torch.manual_seed(0)
    device = torch.device(args.device)
    dtype = torch.bfloat16 if args.device == "cuda" else torch.float32
    family, kwargs = config_kwargs(args.shape, args.layers, args.tokens)
    config = getattr(transformers, f"{family}Config")(**kwargs)
    model = getattr(transformers, f"{family}ForCausalLM")(config).to(device=device, dtype=dtype)
    params = sum(parameter.numel() for parameter in model.parameters())
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    model.enable_input_require_grads()
    model = get_peft_model(model, LoraConfig(r=RANK, lora_alpha=2 * RANK, target_modules="all-linear",
                                             lora_dropout=0.0))
    model.train()
    full_layers = variant["full_layers"] if variant["full_layers"] >= 0 else config.num_hidden_layers // 2
    selective_recompute(model, full_layers)
    optimizer = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=1e-4)
    generator = torch.Generator().manual_seed(1)
    lengths = [int(x) for x in torch.randint(args.tokens // 8, args.tokens // 2, (64,), generator=generator)]

    def batch(step: int) -> dict:
        rows, used, index = [], 0, step * 7
        while used < args.tokens:                                  # examples until the token budget is full
            n = min(lengths[index % len(lengths)], args.tokens - used)
            ids = torch.randint(0, vocab, (n,), generator=generator).tolist()
            rows.append({"input_ids": ids, "labels": ids})
            used, index = used + n, index + 1
        if variant["packed"]:
            return {k: v.to(device) for k, v in flatten([{"examples": rows}]).items()}
        width = max(len(r["input_ids"]) for r in rows)
        ids = torch.zeros((len(rows), width), dtype=torch.long)
        labels = torch.full((len(rows), width), -100)
        mask = torch.zeros((len(rows), width), dtype=torch.long)
        for i, r in enumerate(rows):
            ids[i, :len(r["input_ids"])] = torch.tensor(r["input_ids"])
            labels[i, :len(r["labels"])] = torch.tensor(r["labels"])
            mask[i, :len(r["input_ids"])] = 1
        return {"input_ids": ids.to(device), "labels": labels.to(device), "attention_mask": mask.to(device)}

    if args.device == "cuda":
        torch.cuda.reset_peak_memory_stats()
    trained, started, positions = 0, None, 0
    for step in range(args.steps + 1):
        inputs = batch(step)
        positions = max(positions, int(inputs["input_ids"].numel()))
        if step == 1:                                              # the first step warms up (allocator, kernels)
            if args.device == "cuda":
                torch.cuda.synchronize()
            started = time.perf_counter()
        loss = causal_lm_loss(model, inputs) if variant["chunked"] else model(**inputs).loss
        loss.backward()
        optimizer.step()
        optimizer.zero_grad(set_to_none=True)
        if step >= 1:
            trained += int((inputs["labels"][..., 1:] != -100).sum())
    if args.device == "cuda":
        torch.cuda.synchronize()
    elapsed = time.perf_counter() - started
    peak = (torch.cuda.max_memory_allocated() / 2 ** 20 if args.device == "cuda"
            else resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
    return {"variant": args.variant, "device": args.device, "shape": args.shape, "layers": config.num_hidden_layers,
            "tokens_per_step": args.tokens, "steps": args.steps, "peak_mb": round(peak),
            "peak_kind": "cuda_allocated" if args.device == "cuda" else "process_rss",
            "trained_tokens_per_s": round(trained / elapsed, 1), "loss": round(float(loss), 4),
            "full_layers": full_layers, "params": params, "max_positions": positions,
            **estimate(args.shape, params, config.num_hidden_layers, positions, variant["chunked"], full_layers)}


def config_kwargs(shape: str, layers: int, tokens: int) -> tuple[str, dict]:
    """(the transformers family, the config's keyword arguments) of a random-weight model of that shape."""
    hidden, n_layers, heads, kv, intermediate, vocab = SHAPES[shape]
    kwargs = {"hidden_size": hidden, "num_hidden_layers": layers or n_layers, "num_attention_heads": heads,
              "num_key_value_heads": kv, "intermediate_size": intermediate, "vocab_size": vocab,
              "max_position_embeddings": max(4096, tokens), "use_cache": False, **QWEN3.get(shape, {})}
    return ("Qwen3" if shape in QWEN3 else "Qwen2"), kwargs


def estimate(shape: str, params: int, layers: int, positions: int, chunked: bool, full_layers: int) -> dict:
    """The planner's estimate of the same step (lora_memory.estimate_mb, LoRA in bf16, every linear adapted)."""
    from types import SimpleNamespace

    from lora_memory import CUDA_OVERHEAD_MB, estimate_mb

    hidden, _, _, _, _, vocab = SHAPES[shape]
    facts = SimpleNamespace(params_b=params / 1e9, n_layers=layers, hidden=hidden, vocab=vocab)
    need = estimate_mb(facts, "bf16", positions, 1, RANK, chunked=chunked, full_layers=full_layers)
    return {"estimate_mb": need, "estimate_allocated_mb": need - CUDA_OVERHEAD_MB}


def free_cuda_mb() -> int | None:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=20).stdout
        return max(int(line) for line in out.split())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--device", default="cpu", choices=("cpu", "cuda"))
    parser.add_argument("--shape", default="qwen0.5b", choices=sorted(SHAPES))
    parser.add_argument("--layers", type=int, default=0, help="fewer decoder layers than the shape (0 = the shape's)")
    parser.add_argument("--tokens", type=int, default=2048, help="tokens per step")
    parser.add_argument("--steps", type=int, default=3)
    parser.add_argument("--variants", default=",".join(VARIANTS))
    parser.add_argument("--timeout", type=int, default=240, help="seconds per variant")
    parser.add_argument("--min-free-mb", type=int, default=6144)
    parser.add_argument("--out", help="JSON file of the results")
    parser.add_argument("--child", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child:
        args.variant = args.child
        print(json.dumps(child(args)), flush=True)
        return 0
    if args.device == "cuda":
        free = free_cuda_mb()
        if free is None or free < args.min_free_mb:
            print(f"Not measured: {free} MB free on the GPU, {args.min_free_mb} MB needed", file=sys.stderr)
            return 2
    results = []
    for name in args.variants.split(","):
        command = [sys.executable, str(Path(__file__).resolve()), "--child", name, "--device", args.device,
                   "--shape", args.shape, "--layers", str(args.layers), "--tokens", str(args.tokens),
                   "--steps", str(args.steps)]
        try:
            done = subprocess.run(command, capture_output=True, text=True, timeout=args.timeout,
                                  env={**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"})
            row = json.loads(done.stdout.strip().splitlines()[-1]) if done.returncode == 0 else \
                {"variant": name, "error": done.stderr.strip().splitlines()[-1:]}
        except subprocess.TimeoutExpired:
            row = {"variant": name, "error": f"over {args.timeout} s"}
        print(json.dumps(row), flush=True)
        results.append(row)
    if args.out:
        Path(args.out).write_text(json.dumps(results, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
