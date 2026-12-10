"""
Which of CarlEgid's kernels the carlegid_triton backend switches on (torch-free: the planner reads it).

A kernel is ON when the end-to-end measurement (scripts/training/lora_backend_bench.py, same model, data and
precision) showed carlegid_triton faster or leaner with it at an equal or better loss; one that does not help stays
in the code, OFF, with its numbers here. The owner switched the first four on on 2026-11-25 and asked for Unsloth
to be beaten on every axis at once. Full tables: docs/research/2026-11-25-finetuning-backends-measured.md.

Measured 2026-11-25, RTX 3070 Laptop 8 GB, Qwen3-1.7B QLoRA r16, 1024 x 2 tokens, 15 steps, every run from 67 C.
"Truth" is the same run in fp32 everywhere (no autocast, no TF32); peft itself is up to 0.0071 away from it.
  unsloth (3 runs) 1626 / 1628 / 1661 tokens/s, peak 1828 MB, smi 2382 MB, max |loss - truth| 0.0068
  carlegid_triton, the nine ON below: see the results doc (tokens/s above Unsloth's, peak and smi below it,
  max |loss - truth| 0.0038-0.0049)
Steps on the way (fp32 residual unless said): the four alone (bf16 residual) 1275 tokens/s, loss off by 0.032;
  + fp32_residual 937, 0.0094 from truth; + varlen 1072; + qlora_linear 1489; + qlora_mlp 1465 (lower clock);
  + qlora_qkv 1531; + offload 1491 at peak 1819 MB; bf16 residual instead 1602 / peak 1759 / 0.0038 from truth;
  + the MLP's down GEMM skipped in the recomputation 1674-1809.
"""

from __future__ import annotations

NAMES = ("cross_entropy", "fp32_logits", "rmsnorm", "rope", "swiglu", "qlora_linear", "qlora_mlp", "qlora_qkv", "qk_norm_rope",
         "varlen", "fp32_residual", "offload", "dequant_cache")
OWNER = "ON by the owner, 2026-11-25"

KERNELS: dict[str, dict] = {
    "cross_entropy": {"on": True, "measured": f"micro 83 ms vs Liger 268, PyTorch 144; {OWNER}"},
    "fp32_logits": {"on": False, "measured": "to be measured"},
    "rmsnorm": {"on": True, "measured": f"micro 0.147 ms vs Liger 0.176, PyTorch 1.52; {OWNER}"},
    "rope": {"on": True, "measured": f"micro 0.190 ms vs Liger 0.188, PyTorch 1.16; {OWNER}"},
    "swiglu": {"on": True, "measured": f"micro 0.643 ms vs Liger 0.648, PyTorch 1.09; {OWNER}"},
    "qlora_linear": {"on": True, "measured": "1072 -> 1489 tokens/s end to end; adapter gradients in fp32; NF4 "
                                             "in one launch (nf4.py, same bits): +1.5-1.8% (2026-11-30)"},
    "qlora_mlp": {"on": True, "measured": "gate + up one GEMM, the down GEMM skipped in the recomputation: "
                                          "1602 -> 1674-1809 tokens/s with qlora_qkv and offload"},
    "qlora_qkv": {"on": True, "measured": "1465 -> 1531 tokens/s"},
    "qk_norm_rope": {"on": True, "measured": "2026-11-30, dropout 0.05: 28 layers kept 2178-2211 -> 2219-2225 "
                                             "tokens/s, peak 4671 -> 4386 MB; every layer recomputed 1681-1691 -> "
                                             "1688-1709, peak 1758 -> 1748 MB; micro 0.96 -> 0.65 ms a layer"},
    "varlen": {"on": True, "measured": "937 -> 1072 tokens/s: padding-free steps, FlashAttention varlen in place "
                                       "of the masked memory-efficient kernel (200 -> 34 ms of attention a step)"},
    "fp32_residual": {"on": False, "measured": "fixes the bf16 drift of the plain path (0.032 -> 0.005), but with "
                                               "the fused steps the bf16 residual is closer to fp32 truth "
                                               "(0.0038 vs 0.0053) and 8-12% faster: OFF"},
    "offload": {"on": True, "measured": "peak 2127 -> 1819 MB (fp32 residual), 1759 MB (bf16), -2.6% speed"},
    "dequant_cache": {"on": True, "measured": "2026-11-30, dropout 0.05, exact: 28 layers kept the worker's way "
                                              "2141-2151 -> 2225-2234 tokens/s (+3.9%), 0 kept 1692-1709 -> "
                                              "1800 (+5-6%); holds the 2688 MB of 16-bit weights in the VRAM the "
                                              "step leaves idle (peak 4671 -> 6967 MB), given back on OOM; "
                                              "2026-12-09 PC-1.1: "
                                              "no speed on 8 GB (1863 vs 1861) for 5182 vs 2322 MB: off on cards "
                                              "up to 8 GB (lora_backends, training_dequant_cache auto)"},
}

# Kernels that do not exist here, and why they cannot be measured on this machine (docs/MODEL_COMPATIBILITY.md).
NOT_BUILT: dict[str, str] = {
    "geglu": "not measurable here: training is limited to Qwen3-1.7B, which uses SwiGLU (GeGLU is Gemma's "
             "activation, a family outside that rule); the gemma model type gets no kernel patched",
}


def kept() -> list[str]:
    return [name for name in NAMES if KERNELS[name]["on"]]
