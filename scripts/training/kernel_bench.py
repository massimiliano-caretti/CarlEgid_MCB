"""
Micro-benchmark of CarlEgid's training kernels (carlegid_kernels/, TRK-1) against Liger's kernels (when
liger-kernel is installed: its public functional API) and plain PyTorch, forward + backward, at the shapes of a
real base model (default: Qwen3-1.7B, 2048 tokens), in bf16. Per kernel and implementation: the median time
(triton.testing.do_bench) and the peak memory above the inputs. A minute or two of GPU.

    ~/miniforge3/bin/python scripts/training/kernel_bench.py --tokens 2048 --out kernels.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
SHAPES = {"qwen3-1.7b": {"hidden": 2048, "intermediate": 6144, "vocab": 151936, "heads": 16, "kv_heads": 8,
                         "head_dim": 128}}


def cases(shape: dict, tokens: int, torch):                # pragma: no cover - needs a GPU
    from carlegid_kernels import cross_entropy, rmsnorm, rope, swiglu
    from lora_loss import linear_cross_entropy as chunked_pytorch
    try:
        from liger_kernel.transformers import functional as liger
    except ImportError:
        liger = None
    bf16, cuda = torch.bfloat16, "cuda"
    h, inter, vocab = shape["hidden"], shape["intermediate"], shape["vocab"]
    heads, kv, d = shape["heads"], shape["kv_heads"], shape["head_dim"]
    x = torch.randn(tokens, h, device=cuda, dtype=bf16)
    w = torch.ones(h, device=cuda, dtype=bf16)
    g, u = torch.randn(tokens, inter, device=cuda, dtype=bf16), torch.randn(tokens, inter, device=cuda, dtype=bf16)
    q = torch.randn(1, tokens, heads, d, device=cuda, dtype=bf16).transpose(1, 2)
    k = torch.randn(1, tokens, kv, d, device=cuda, dtype=bf16).transpose(1, 2)
    angles = torch.randn(1, tokens, d // 2, device=cuda)
    cos, sin = (torch.cat([angles.cos()] * 2, -1).to(bf16), torch.cat([angles.sin()] * 2, -1).to(bf16))
    head = torch.randn(vocab, h, device=cuda, dtype=bf16) * 0.02
    labels = torch.randint(0, vocab, (tokens,), device=cuda)
    labels[: tokens // 4] = -100                          # a prompt share, as in chat data

    def plain_ce(hidden, weight):
        return torch.nn.functional.cross_entropy((hidden @ weight.t()).float(), labels, ignore_index=-100)

    table = {
        "rmsnorm": ((x, w), {"carlegid": lambda a, b: rmsnorm.rms_norm(a, b, 1e-6),
                             "pytorch": lambda a, b: rmsnorm.reference(a, b, 1e-6),
                             "liger": liger and (lambda a, b: liger.liger_rms_norm(a, b, 1e-6, in_place=False))}),
        "rope": ((q, k), {"carlegid": lambda a, b: rope.apply_rotary(a, b, cos, sin),
                          "pytorch": lambda a, b: rope.reference(a, b, cos, sin),
                          "liger": liger and (lambda a, b: liger.liger_rope(a, b, cos, sin))}),
        "swiglu": ((g, u), {"carlegid": swiglu.silu_mul, "pytorch": swiglu.reference,
                            "liger": liger and liger.liger_swiglu}),
        "cross_entropy": ((x, head), {
            "carlegid": lambda a, b: cross_entropy.linear_cross_entropy(a, b, labels),
            "pytorch": plain_ce,
            "pytorch_chunked": lambda a, b: chunked_pytorch(a, b, labels),
            "liger": liger and (lambda a, b: liger.liger_fused_linear_cross_entropy(a, b, labels))}),
    }
    return table


TRAINED = {"rmsnorm": (True, False), "rope": (True, True), "swiglu": (True, True), "cross_entropy": (True, False)}


def measure(fn, inputs, trained, torch, triton) -> dict:   # pragma: no cover - needs a GPU
    """Forward + backward; the norm weight and the head stay frozen, as in LoRA."""
    leaves = [t.detach().clone().requires_grad_(grad) for t, grad in zip(inputs, trained)]

    def step():
        out = fn(*leaves)
        outs = out if isinstance(out, tuple) else (out,)
        torch.autograd.backward(outs, [torch.ones_like(o) for o in outs])
        for leaf in leaves:
            leaf.grad = None
    step()
    torch.cuda.synchronize()
    base = torch.cuda.memory_allocated()
    torch.cuda.reset_peak_memory_stats()
    step()
    torch.cuda.synchronize()
    peak = torch.cuda.max_memory_allocated() - base
    ms = triton.testing.do_bench(step, warmup=10, rep=60)
    return {"ms": round(ms, 3), "peak_mb": round(peak / 2 ** 20, 1)}


def main(argv=None) -> int:                                # pragma: no cover - needs a GPU
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--shape", default="qwen3-1.7b", choices=sorted(SHAPES))
    parser.add_argument("--tokens", type=int, default=2048)
    parser.add_argument("--kernels", default="rmsnorm,rope,swiglu,cross_entropy")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    import torch
    import triton
    table = cases(SHAPES[args.shape], args.tokens, torch)
    results = {}
    for name in args.kernels.split(","):
        inputs, implementations = table[name]
        results[name] = {}
        for who, fn in implementations.items():
            if fn:
                results[name][who] = measure(fn, inputs, TRAINED[name], torch, triton)
                torch.cuda.empty_cache()
        print(json.dumps({name: results[name]}), flush=True)
    if args.out:
        Path(args.out).write_text(json.dumps({"shape": args.shape, "tokens": args.tokens, "results": results},
                                             indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
