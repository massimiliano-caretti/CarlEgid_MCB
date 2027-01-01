# GGUF quantisation chosen by measure (I213 E1), checked 2026-12-01

## What was built

- `scripts/training/lora_quant_choice.py`, standard library only. It takes the merged model's f16 GGUF, quantizes it
  into each candidate type with `llama-quantize`, and measures the f16 file and every candidate with
  `llama-perplexity` on the same held-out text. The candidates are Q4_K_M, Q5_K_M, Q6_K and Q8_0, limited to the types
  the installed `llama-quantize` lists; `--types` can name other types from `lora_imatrix.OFFERED`. When an
  importance matrix is given, it is used for the types it improves. The run is CPU-only by default: `-ngl 0`, with
  no CUDA device visible.
- Pre-registered rule (`choose()`): take the smallest file whose perplexity is within +2% of the f16 file's. If no
  file is within the margin, take the one with the lowest perplexity. The chosen file becomes `model-auto.gguf`, and
  the candidates not chosen (written as `model-candidate-<type>.gguf`, so an earlier fixed-type export's
  `model-<type>.gguf` is never touched) are removed, unless `--keep-candidates` is given. A held-out text under two
  contexts (1024 tokens, estimated) is refused when the export is planned. Everything measured is written to
  `<export>/quant_choice.json`.
- Wiring, opt-in only: `quantize: auto` in `lora_export.plan_export`, which `train_lora.py --export-ollama --route
  merged --quantize auto [--perplexity-text FILE] [--quant-margin 0.02]` passes through. The held-out text is the
  run's `validation.jsonl` as plain text (`lora_calibration.row_text`, capped at about 40 chunks of 512 tokens) or a
  named file. Without `auto`, the plan is the same as before: the new `quant_choice` field is left out of
  `export.json`, and the command line calls `export_ollama` exactly as before. The engine's export tool still offers
  only the fixed types.

## Real check

Method: Qwen3-1.7B (the base model; there is no tuned run to merge) was converted to f16 GGUF with llama.cpp's
`convert_hf_to_gguf.py` from a local llama.cpp checkout, then measured with the installed b12359 `llama-quantize` and
`llama-perplexity`. The held-out text was 92 KB of this repository's research notes (never seen by the model; 6
chunks of 512 tokens = 3072 tokens scored), on the CPU with 16 threads. Nothing went into Ollama.

| Type | File | Perplexity | vs f16 | Quantize s | Perplexity s |
|---|---|---|---|---|---|
| f16 | 4070 MB | 44.499 | - | - | 241 |
| Q4_K_M | 1282 MB | 47.272 | +6.23% | 119 | 215 |
| **Q5_K_M** | **1472 MB** | **44.654** | **+0.35%** | 104 | 209 |
| Q6_K | 1673 MB | 44.656 | +0.35% | 83 | 230 |
| Q8_0 | 2165 MB | 44.432 | -0.15% | 57 | 281 |

**Choice by the rule: Q5_K_M.** It is the smallest file within 2% of f16 (limit 45.389); Q4_K_M is 6.2% above.
The whole step took 26 minutes.

## Caveats

- The machine was heavily loaded by other jobs (load average about 100), so the times above are pessimistic. Each
  perplexity covers only 3072 tokens to keep the run short. llama-perplexity's own +/- (about 4 points) is the
  spread of one model's estimate, not of the paired difference. The ranking of Q4_K_M against the others is clear;
  Q5_K_M and Q6_K are equal within noise on this text. A tuned model should be checked on its own validation text,
  which is the default.
- KL divergence to the f16 logits (`llama-perplexity --kl-divergence`) would be a less noisy paired measure; it is
  not used here because the item asks for perplexity.
