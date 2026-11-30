# CarlEgid's training engine against Unsloth, measured (2026-11-30)

The owner asked to rewrite the training engine "like Unsloth, but better". The method (owner's approval,
2026-11-30) is clean-room:

1. A separate reader studied Unsloth's installed code (unsloth and unsloth_zoo 2026.11.10, read only) and wrote down
   ideas only, with no code and no names: docs/research/2026-11-30-unsloth-clean-room-ideas.md. Unsloth's files are
   a mix of Apache-2.0, LGPL-3.0 and AGPL-3.0, so nothing is copied.
2. The writer checked each idea against CarlEgid's own kernels (scripts/training/carlegid_kernels/, written from
   scratch on 2026-11-25, TRK-1) and built what was missing, measuring before and after.

Machine: RTX 3070 Laptop, 8 GB. Model: Qwen3-1.7B, QLoRA rank 16, 1,024 tokens x batch 2, seed 42. Only the 1.7B, no
RL (the owner's scope for now). The card ran at 66-87 °C; a browser used the GPU during part of the afternoon, so
every comparison below is made of runs in alternate order, each started at the same temperature.

## Where CarlEgid stood

The engine comparison of G:001.0617 had left out CarlEgid's best engine (`carlegid_triton`: the bench's default
list did not have it). Measured again, two passes in reverse order:

| engine | pass 1 | pass 2 | peak memory | GPU memory (smi) | loss off peft |
| --- | --- | --- | --- | --- | --- |
| carlegid_triton | 1,788 tok/s | 1,747 | 1,752 MB | 2,346 MB | 0.011-0.017 |
| unsloth | 1,790 | 1,753 | 1,828 MB | 2,382 MB | 0.012-0.014 |

A tie on speed (within 0.4%), CarlEgid lighter by 76 MB.

## What the study showed CarlEgid already had

The reader's three largest items were already in CarlEgid's kernels: the loss gradient made in the forward (no logits
recomputed), only the labelled rows through the head, and the adapter product written first with the base GEMM
accumulating on it. CarlEgid is also ahead where Unsloth is not fused: q / k / v and gate / up as single base GEMMs,
and adapter gradients in fp32.

## Layers that are not recomputed (beyond Unsloth)

Unsloth recomputes every layer in the backward. With the free VRAM measured, CarlEgid now keeps the activations of
the layers that fit (setting `mlresearch.training_recompute: auto`, now the default) and recomputes only the others.
The gradients are the same.

Bench, carlegid_triton, two passes in reverse order (the first pass was slowed by another program on the GPU; the
order inside each pass is the same):

| layers kept | offload | pass 1 | pass 2 | peak memory |
| --- | --- | --- | --- | --- |
| 0 | on | 1,516 | 1,763 | 1,752 MB |
| 0 | off | 1,534 | 1,769 | 1,859 MB |
| 14 | off | 1,697 | 2,012 | 3,239 MB |
| 28 | off | 2,002 | **2,285** | 4,671 MB |

Keeping all 28 layers is 30-32% faster at the same loss. The offload of saved activations to RAM is switched off
when layers are kept (it would move every kept activation and back).

## The training worker was not using the fused kernels

Run through CarlEgid's real training worker (the HF Trainer, the run guards, checkpoints), each kept layer cost twice
the memory of the bench. The cause: the worker's LoRA dropout is 0.05 by default (the bench uses 0), and the fused
QLoRA steps fell back to peft's own layers when dropout was on. So real CarlEgid runs never had the speed measured
against Unsloth.

Dropout now runs inside the fused steps, with no mask stored: each call draws a seed from the CPU generator (gradient
checkpointing restores it when it replays a layer, so the replay draws the same seed), and a Triton kernel makes the
random number in registers (Philox), so applying the dropout is one pass. Cost of dropout 0.05 against 0 in the
bench: 20% with PyTorch's random tensors, 8.5% with the Triton kernel (1,617-1,644 against 1,769-1,787 tok/s).

The real worker, default settings (dropout 0.05), 20 steps, runs in alternate order:

| run | tok/s | 20 steps | peak allocated | loss |
| --- | --- | --- | --- | --- |
| this morning (fused steps bypassed) | 1,287-1,351 | | 2,178 MB | 3.453 |
| every layer recomputed, dropout fused | 1,557-1,566 | 25.7 s | 2,178 MB | 3.453 |
| `auto`: 28 layers kept | **1,949** | **20.6 s** | 5,216 MB | 3.454 |

The default CarlEgid run is now 46% faster than this morning on this machine.

## Stability

- **Out of memory with layers kept:** the step is run again with every layer recomputed and the offload back on, and
  the log and progress.json say so (`memory_retreat`). Tested for real: the process capped at 35% of the card
  (2.7 GB) with 28 layers asked; the first step ran out of memory, the run went on and saved its adapter. A
  Triton kernel launch that runs out of memory raises a plain RuntimeError: it is recognised too. Not with several
  GPUs (one rank alone would leave the others waiting).
- **NaN or infinite gradients:** the step is skipped (no weight and no AdamW moment touched), counted in
  progress.json (`nonfinite_steps`) and written in the log; three in a row stop the run with "training diverged ...
  lower the learning rate or check the data". Before, a NaN went into every adapter weight and the run went on to
  the end with a dead adapter, and the logged loss hid it. Unsloth has no such guard either. Not with fp16, whose
  scaler skips its own infinite steps.
- The memory estimate for kept layers is per engine: carlegid_triton keeps about 108 MB a layer at 2,048 tokens
  (factor 15 bytes per token x hidden, with a margin), the other engines keep the old factor 34.

## Next (from the reader's ranked list, not done yet)

- A cache of dequantised 4-bit weights in idle VRAM (exact; about 3-4%, at a visible memory cost).
- Cheaper Triton launches and no host syncs in the step (about 1-4%).
- One-launch NF4 dequantisation kernel bit-exact with bitsandbytes (about 1-2%).
- Fused Qwen3 QK-norm + RoPE (about 1-2%).
- Dropout: one GEMM for gate / up and for q / k / v again with dropout on (the 8.5% left).
- Loss precision past the softmax cliff, the stochastic-rounding merge for export.
