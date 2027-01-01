# NF4 loads that keep some layers in bf16, and fine-tunes evaluated in bf16 (INF-9, 2026-12-01; the evaluation on, the kept layers off until their speed run)

## The measurement the item cites

The inference speed study of 2026-11-25 (the study the TODO list's INF items come from; neither it nor its
`nf4_quality_bench.py` prototype is in this repository, so its numbers are quoted here) measured Qwen3-1.7B on the
PyTorch path. Mean KLD from the bf16 model: plain NF4 0.141 (top-1 agreement
77.9%, perplexity +9.6%); `v_proj` + `down_proj` in bf16 0.079 (-44%, top-1 83.9%) for +588 MB of weights; the
first two and last two layers in bf16 0.068 (-52%) for +1008 MB. Per extra MB, `v_proj` / `down_proj` is the better
buy (1.06e-4 KLD per MB against 0.72e-4). The same study notes that NF4's KLD is several times GGUF Q4_K_M's
(0.025-0.04), so a fine-tune judged in NF4 is judged with a noisier model than the GGUF that ships. The spot check
below repeats the measurement with the exact load options of this code.

## What changed

- **`steering.nf4_keep_bf16`** (off | vproj_downproj | edge_layers; **off by default** until the decode-speed run below,
  `vproj_downproj` once it passes; `v_proj_down_proj` is read as `vproj_downproj`). A 4-bit model of
  the PyTorch path (a steered model, a model of the arena, a fine-tune chatted with through "Chat with it" set to
  4bit) keeps some layers in bf16. `vproj_downproj` keeps every `v_proj` and `down_proj`. `edge_layers` keeps every
  linear layer of the first and the last two decoder layers, built from config.json's `num_hidden_layers`. The list
  goes to `BitsAndBytesConfig(llm_int8_skip_modules=...)` (`engine/llm/activation_steering/nf4_keep.py`).
  - The names are full module names (`model.layers.3.mlp.down_proj`; Qwen3's `self_attn.{q,k,v,o}_proj` and
    `mlp.{gate,up,down}_proj`, checked in transformers 5.15's `modeling_qwen3.py`). Older transformers match by
    equality, newer ones by a regex at the start of the name. A bare `down_proj` or a `model.layers.1` prefix would
    be matched differently (the prefix also catches layers 10-19). A unit test runs transformers' own
    `should_convert_module` on every linear layer of Qwen3-1.7B, for both modes, and checks that exactly the chosen
    ones are kept.
  - A skip list replaces transformers' default list, so `lm_head` is listed too, as the default does.
  - Only decoder-only families with the usual layer names (llama, mistral, qwen2, qwen3, gemma 1-3 text, olmo2,
    granite). Any other model, and any multimodal model, loads in plain NF4, and the reason is logged.
  - **Only when the extra VRAM is free at load.** The extra memory is computed from config.json (the weights kept
    times 2 bytes minus the NF4 0.516 bytes). When the free VRAM holds the plain NF4 load, the reserve and the extra,
    the layers are kept. The extra never unloads Ollama's models by itself: they are unloaded only when the plain NF4
    load needs it, and the extra is then checked again on the freed memory. Otherwise the model loads in plain NF4
    with a log line (`... MB free, the layers kept in bf16 need ... MB more than plain NF4 ...: plain NF4 load`).
    Off (or YAML's bare `off`) sends exactly the load options of before (the worker's spec has no new key).
  - **What the owner sees.** Settings > Steering shows each GPU model's VRAM: the load's weights, and with a mode on
    the total with the kept layers (Qwen3-1.7B in 4bit with vproj_downproj, from its 4.06 GB of bf16 weights: `about
    2024 MB of VRAM, 2605 MB with layers kept in bf16 (only when free)`). The
    running line says which mode the load used (`layers kept in bf16: vproj_downproj`), plain NF4 saying nothing.
- **`mlresearch.training_eval_bf16`** (off | auto; **auto by default**). A QLoRA run's last evaluation is run again on
  the bf16 base plus the saved adapter, the same validation set, trainer and collator. That is what an export serves.
  It runs only when the bf16 weights and one evaluation batch fit both in the free VRAM and in the run's planned
  budget (`scripts/training/lora_eval_bf16.py`). `metrics/eval.json` then holds the bf16 metrics with
  `eval_precision: bf16` and the NF4 loss as `quantised_eval_loss` (its `quantised_precision` beside it: nf4, or
  FEAT-16's fp4 / int8). Otherwise it keeps the NF4 metrics with `eval_precision: nf4` and the reason in `eval_bf16`
  ("not run: ...", "failed: ..."), which names the exported GGUF as the reference. Nothing in the bf16 pass can fail
  a run: the adapter is already saved.
  - Not for a run on several GPUs, a GPU that computes in fp16 (no bf16), a vision model or a full fine-tuning;
    their eval.json says why. The plan carries the setting only for a QLoRA run on a CUDA / ROCm GPU
    (`lora_backends.choose`).
  - The checkpoint list (`lora_checkpoints.py`) still ranks the final adapter by its NF4 loss, the precision of every
    checkpoint's logged loss, so "best" never compares a bf16 loss with NF4 ones. Run comparison shows
    `eval.precision` beside `eval.loss`.
  - The keep gate (`scripts/training/keep_gate.py`) already scores a tuned model on the bf16 base (holdout leg) and as
    its exported Ollama GGUF (run_eval leg), never on NF4: unchanged.

## Why these defaults

- `off` for the kept layers, `vproj_downproj` once measured: the quality measurement is in this note and covers
  Qwen3-1.7B, the base of the fine-tunes and of the arena's PyTorch models. It halves the divergence for about 0.6 GB,
  and it is applied only when that memory is free, so it never makes a load fail or evicts the chat model that plain
  NF4 would have left alone. Its decoding speed is not measured yet, and the off-features rule (R8) keeps a feature
  off until its evidence is in: eval/off_status.yaml names the run that switches it on (queued below).
- `auto` for the evaluation: the NF4 loss is not the quality of what ships. The bf16 pass runs only when it fits and
  falls back to NF4 with the reason written down.

## Measured: a spot check that the option takes effect

- **Machine and model:** RTX 3070 Laptop with 8 GB, Qwen3-1.7B (bf16 safetensors), transformers 5.15, bitsandbytes
  0.50.2.
- **Run:** one flock-guarded run of about 1 minute on 2026-12-01, started after the "is anyone chatting" check.
- **Text:** 8 windows of 512 tokens from the repository's README, docs/MODEL_ARENA.md and steer_core.py.
- **KLD:** the mean per-token KL(bf16 || variant) of the next-token distributions, in nats. The variants were loaded
  with the exact `bnb_options` the worker builds.
- **Weights:** `torch.cuda.memory_allocated()` after the load.

| Load | Linear layers kept in bf16 | Weights (MB) | Extra vs NF4 (MB) | KLD vs bf16 |
|---|---|---|---|---|
| bf16 | 196 of 196 | 3282 | | 0 |
| NF4 (off) | 0 | 1359 | | 0.271 |
| NF4 + vproj_downproj | 56 (every v_proj, down_proj) | 1922 | +563 (planned +581) | 0.136 |
| NF4 + edge_layers | 28 (layers 0, 1, 26, 27) | 1635 | +276 (planned +285) | 0.202 |

- **vproj_downproj** halves the divergence, the same relative gain as the study (0.141 -> 0.079 for +588 MB). The
  absolute values differ because the text and the windows differ.
- **edge_layers** costs half the memory and gains about a quarter.
- **The plan's extra-memory estimate** is within 3% of the measured weights. It errs on the safe side, so the fit
  check never under-reserves.

## Queued GPU runs (not run: the GPU is busy with other long runs)

1. **The bf16 evaluation live check** (`training_eval_bf16: auto`). One QLoRA run of Qwen3-1.7B on the 8 GB GPU with
   a validation set: eval.json says `eval_precision: bf16`, with `quantised_eval_loss` beside it; the peak VRAM of the
   second evaluation stays within the plan's budget; the extra wall time of the second evaluation is recorded. If
   the NF4 model's memory is not given back (a reference left behind), the pass falls back to NF4 with "not run: ...
   MB usable": that would be the finding to fix.
2. **Decode speed of the kept layers.** Steered Qwen3-1.7B in 4-bit, the same prompt and 256 new tokens, plain NF4
   against `vproj_downproj`, 5 runs each: tokens per second and peak VRAM. The quality gain is measured; this checks
   that the bf16 matmuls do not slow decoding (they are expected to be as fast or faster than dequantised NF4). A
   slowdown above 10% would be the reason to go back to `off`.
