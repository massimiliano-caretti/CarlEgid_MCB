"""
CarlEgid's own training kernels (TRK-1), written from scratch in Triton from the maths of each operation, each with
a pure-PyTorch fallback (no Triton, no CUDA / ROCm GPU, or CARLEGID_KERNELS=fallback):

  cross_entropy.py  linear head + cross-entropy over token chunks, labelled rows only, the gradient written in
                    place of the logits (never the full token x vocabulary logits);
  rmsnorm.py        RMSNorm forward and backward in one pass each (several rows per program for small widths);
  rope.py           rotary position embedding of q and k in one launch, the backward the same rotation reversed;
  swiglu.py         silu(gate) * up and its backward without the intermediate activations;
  qlora_linear.py   a QLoRA projection (4-bit base + adapter) in one autograd step, adapter gradients in fp32;
  qlora_mlp.py      the whole QLoRA MLP: gate + up one GEMM, the activation in place, down skipped when recomputed;
  qlora_qkv.py      q / k / v of an attention as one QLoRA GEMM;
  varlen.py         padding-free packed steps with variable-length (FlashAttention) attention;
  offload.py        the step's large saved activations in pinned CPU memory between forward and backward.

patch.py switches them on in a Hugging Face model (Llama / Qwen2 / Qwen3 / Mistral families only); registry.py
(torch-free) says which ones the end-to-end measurement kept. Importing this package imports nothing heavy.
"""
