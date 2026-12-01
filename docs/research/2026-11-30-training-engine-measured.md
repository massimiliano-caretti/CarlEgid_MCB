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

## The ranked list, built and measured (G:001.0619)

Six items in parallel, each written from the ideas document only, each measured before / after under one shared GPU
lock (one timing at a time), then merged and measured together. Details and raw numbers: 2026-11-30-trk2-A.md to -F.md.

| item | result | kept |
| --- | --- | --- |
| A. NF4 dequantisation in one launch, bit-exact with bitsandbytes | +1.6-2.7% (worker path) | on |
| A. cache of dequantised weights in idle VRAM (exact; given back first on out-of-memory) | +3.9-6% when it holds 2.7 GB | on |
| B. LoRA dropout inside the adapter GEMMs (Philox in registers, no dropped copy) | dropout 0.05: +6.7-7.3%; its cost 8.8% -> 1-2% | on |
| C. Qwen3 q / k RMSNorm + RoPE in one pass each way | +0.7-1.3%, -285 MB with 28 layers kept | on |
| D. host syncs 9 -> 2 per step, cheaper launches | speed-neutral (the GPU is busy 98.7-99.5% of the step) | on |
| D. loss past the softmax cliff (softplus / expm1 form) | rel. error 1.0 -> <= 4e-7 at 17-30 nats, no cost | on |
| E. activation offload by layer, planned from the budget | a tie (+0.4-1.0%, more memory) | built, planning off |
| F. stochastic / float32 rounding of the merged export | stochastic better at 20 steps, worse at 100 | options, default nearest |

All together, the real worker on the chat data (QLoRA, dropout 0.05, `training_recompute: auto`, 28 layers kept,
20 steps, runs in B A A B order):

| | tok/s | peak allocated | loss |
| --- | --- | --- | --- |
| G:001.0618 | 2017 / 1981 | 5217 MB | 3.4543 / 3.4542 |
| G:001.0619 | 2141 / 2170 | 5978 MB | 3.4533 / 3.4536 |

+7.8%. The sum of the single gains is larger because on the chat data (longer batches, a larger step swing) the
cache finds 1.1 GB beside the 28 kept layers, not the 2.7 GB of the bench. Out-of-memory with the cache full, tried
for real (memory capped at 72%): the cache was given back at step 4, the 28 layers stayed, the run finished.

Note: before 0619 the bench's `--full-layers` left the activation offload on (every kept activation went to RAM and
back), which the worker never does; the bench now keeps layers as the worker does.

## torch.compile as a backend option (I213 A4, 2026-12-01): built OFF, A/B not run yet

Written from the ideas document (section 6.1) only: `scripts/training/lora_compile.py` compiles each decoder layer
in place (`nn.Module.compile`, default mode: no max-autotune, no CUDA graphs), so the gradient-checkpointing wrapper
and the hooks stay outside the region and the layers share one compiled graph per shape. The padded batches are cut
to multiples of 256 tokens (`bucket_width`: at most seq_len / 256 shapes, the recompile limit raised to match);
packed rows, unsloth and non-GPU runs stay eager. `TrainingOptions.compile` (setting `mlresearch.training_compile`,
absent = off) -> `plan.compile` -> the worker. The bench takes `--compile` (implies `--bucket 256`) and `--bucket N`
alone, so the compiler's gain can be told from the padding's cost; each row records `compile`, `bucket`,
`warmup_s` (the first-step compile time is in it), `compiled_graphs` and `graph_breaks`.

Checked on the CPU (tiny Qwen2, 2 layers): the compiled layers give the eager loss and gradients (aot_eager in the
default test run; inductor with `--run-slow`, 85 s on a loaded CPU).

The GPU A/B did not run in this wave: the GPU lock had a queue of 20-27 other runs for over an hour. The minimal
set, about 15 min inside the lock (three rows: the eager reference, the same with 256-token buckets, compiled):

    SP=<scratchpad>; flock $SP/gpu.lock bash -c 'for extra in "" "--bucket 256" "--compile"; do
      ~/miniforge3/bin/python scripts/training/lora_backend_bench.py --model $SP/qwen3-1.7b \
        --backends carlegid_triton --steps 25 --cool-c 60 --work $SP/compile_ab/work \
        --out $SP/compile_ab/tuning.json --merge $extra; done'

Switch it on only if the compiled row beats the EAGER reference (not only the bucketed one) in tokens/s with an
equal loss and no extra VRAM; until then it stays off.

## Next

- Fewer kept layers and a fuller cache on chat data (which one pays more per MB, measured).
- fp32 logits for the loss (~0.6% cost, more exact than any cliff fix).
- `--rounding float32` in the export plan when llama.cpp's converter is found.
