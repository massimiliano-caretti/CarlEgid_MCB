# SimPO against DPO on 8 GB (CA-9), measured 2026-12-01

## Question

SimPO (`lora_prefs.simpo_loss`) and DPO (`lora_dpo.dpo_loss`) are both selectable preference objectives. CA-9 asks
whether SimPO should become the proposed preference objective on 8 GB. Pre-registered rule
(`pref_objective_bench.decide`): propose SimPO only if its held-out preference accuracy is at least DPO's AND its peak
VRAM is at most DPO's, on the same pairs. Even then the switch is proposed to the owner, not flipped.

## Method

- Tool: `scripts/training/pref_objective_bench.py` (new). Each objective runs in a fresh process, waits while a chat
  is in progress, ComfyUI is busy or the GPU is hot (the guards of `lora_backend_bench.py`), and never asks CarlEgid
  to release its models. Each run sat under the shared GPU `flock` and stayed under 10 minutes.
- Pairs, offline and deterministic: one per docs section (`lora_bench_data.sections`). The prompt is "What does the
  section H of F say?". The chosen answer is that section's text; the rejected answer is the text of a section from
  another file. Both are cut to 480 characters. The held-out pairs are every section of the files whose name hashes
  into 20% (crc32), so no held-out prompt or answer comes from a trained file. 240 training and 120 held-out pairs
  were built; 236 and 111 of them fit 256 tokens. The pairs were written once to `pairs.json` (sha256 prefix
  679a8fb35fdb2984) and reused by both runs.
- Model and setup: Qwen3-1.7B QLoRA (NF4, norms and embeddings in bf16), rank 16 and alpha 32 on the seven
  projections, LoRA start re-initialised from seed 42 per module name, no dropout. AdamW at a constant 5e-5 (the
  planner's DPO cap, which SimPO also gets), gradient clip 1.0, 2 pairs per step, 120 steps (about one epoch), bf16
  autocast. DPO beta 0.1; SimPO beta 2.0 and gamma 1.0 (the worker's defaults).
- Held-out accuracy: the share of held-out pairs whose chosen answer has the higher MEAN token log-probability (the
  measure `rewards/accuracy` uses). For context, the table also gives DPO's own implicit-reward accuracy (the change
  in summed log-probability from the base, chosen above rejected).
- Peak VRAM: `torch.cuda.max_memory_allocated` over the training steps (and nvidia-smi's per-process peak).

## Results (one seed, one run each)

| | DPO | SimPO |
|---|---|---|
| Held-out accuracy before training (base) | 0.514 | 0.514 |
| **Held-out accuracy after (mean log-prob)** | **0.703** | **0.802** |
| Held-out implicit-reward accuracy (DPO's measure) | 0.892 | 0.838 |
| **Peak VRAM, torch allocated** | **3735 MB** | **3397 MB (-338 MB, -9%)** |
| Torch reserved / nvidia-smi process peak | 4254 / 4440 MB | 4254 / 4440 MB |
| Median step | 2.00 s | 1.20 s |
| Wall time (load + 2 scorings + 120 steps) | 371 s | 225 s |
| GPU max temperature / median SM clock | 88 C / 825 MHz | 88 C / 780 MHz |

Paired on the same 111 held-out pairs: DPO alone ranks 4 pairs right, SimPO alone ranks 15; exact McNemar p = 0.019.

**Decision by the rule: propose SimPO** (accuracy 0.802 >= 0.703 at 3397 MB <= 3735 MB). Nothing was changed: the
`objective` default is still `sft`, and the planner and the worker are as they were. The owner decides.

## Caveats

- One seed, 120 steps, one pair set made from documentation. DPO's training loss fell to about 0.001 by step 60
  (memorised); SimPO's, sampled every 20 steps, was still between 0.6 and 3.2 (its target margin gamma keeps it above
zero).
- The headline measure is length-normalised, which is the quantity SimPO optimises. On DPO's own measure
  (summed-log-prob reward) DPO scores higher (0.892 against 0.838). The rule was fixed before the run and uses the
  mean measure, but the margin depends on that choice.
- Step time is not part of the rule. The GPU was near its target temperature in both runs, at similar clocks; most of
  DPO's extra time is its second, reference forward pass.

## Reproduce

    flock <gpu.lock> ~/miniforge3/bin/python scripts/training/pref_objective_bench.py --model <Qwen3-1.7B folder> \
        --objectives dpo --out <report.json> --work <work>
    flock <gpu.lock> ~/miniforge3/bin/python scripts/training/pref_objective_bench.py --model <Qwen3-1.7B folder> \
        --objectives simpo --out <report.json> --work <work>      # keeps the dpo row and decides
