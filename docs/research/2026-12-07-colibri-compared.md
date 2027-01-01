# colibrì compared with CarlEgid (2026-12-07)

colibrì (github.com/JustVugg/colibri, Apache-2.0) is a pure-C inference engine for very large Mixture-of-Experts models:
the dense part stays in RAM, the routed experts are read from the NVMe drive when the router picks them, and a GPU (if
any) holds the hottest experts. Sources read: its README, docs/api.md, docs/benchmarks.md and docs/tuning.md (part of
the README and of api.md only as a summary). Nothing was installed or run; every colibrì number below is the project's
own claim, not measured here.

## What colibrì has that CarlEgid lacks

| # | colibrì | CarlEgid today | Worth doing? |
|---|---|---|---|
| C1 | Models far larger than RAM + VRAM (GLM-5.2 744B in 25 GB of RAM, 0.05-0.1 tok/s cold; DeepSeek V4 Flash 284B at 0.93-1.6 tok/s): experts streamed from disk, an LRU expert cache sized to a RAM budget, a hot set pinned from usage (`.coli_usage`), router-lookahead prefetch (`PILOT=1`, 71.6% of the true top-8 recalled), O_DIRECT and io_uring reads, a second NVMe mirror | llama.cpp keeps experts in RAM (mmap; which layers: see "What we took into our llama.cpp backend"); a model larger than RAM falls back on the page cache, with no expert-aware cache, pinning or prefetch | Yes, as an optional backend (C1a), not by rewriting llama.cpp |
| C2 | Prometheus `GET /metrics` (scheduler, queue, speed) | OTLP push export only (engine/core/telemetry/otlp_exporter.py), no pull endpoint | Yes, small |
| C3 | `POST /v1/images/edits` | `/v1/images/generations` only; image editing exists as a tool | Yes, small |
| C4 | Per-turn profile by phase (expert waits, matmuls, attention, LM head) in a live monitor | turn traces (`/api/traces`) | Partly: a phase split of prefill / decode / tool time per turn in the monitor |
| C5 | Expert map: which experts fire, live | none | No for now: only useful with MoE internals CarlEgid does not own |
| C6 | `--kv-slots N` isolated KV contexts, KV cache saved across sessions (`.coli_kv`) | llama-server `--slot-save-path` on restart, `--cache-reuse 256` | Already close; nothing to do |
| C7 | Vulkan, Metal, HIP, CPU-only builds | through Ollama / llama.cpp, which have them | Nothing: the owner has no Mac and no AMD |
| C8 | A terminal chat (`coli tui`) | `carlegid chat` / `ask` in integrations/cli | Already there |
| C9 | Speculative decoding with an MTP head (int8) | llama-server `--spec-type` (draft-free n-gram) | Measure when a model with an MTP head is installed |

C1a: colibrì speaks the OpenAI and Anthropic protocols, so it can be one more local backend of CarlEgid (an owner
endpoint under remote_models.endpoints already works today with no code; a preset would find a running `coli serve`
by itself). The owner has Inkling-2-Mini (GGUF, 18.7 GB) installed, and colibrì runs that same file: a fair measure
of CarlEgid's llama-server against colibrì on this computer (RTX 3070 Laptop 8 GB, 61 GB RAM, close to colibrì's
machine C) needs only colibrì's source, built here. Not done: it is a download, so it waits for the owner's OK.

## What CarlEgid has that colibrì lacks

- Training: LoRA / QLoRA with CarlEgid's own engine (2,141-2,170 tokens/s on Qwen3-1.7B), DPO / SimPO, merged export
  with quantisation chosen by measure, evaluation sets and a keep gate. colibrì does not train.
- RAG over the owner's documents, with its own benchmark against Open WebUI.
- A coding agent with a sandbox, patch control, a coding benchmark and custom agents; colibrì only documents outside
  coding agents as clients.
- Speech (text to speech, transcription), music, video and image generation in one app; colibrì has image generation
  with one model (Qwen-Image-2.1, non-commercial licence) and audio input on one model family.
- MCP as a client (connectors catalogue) and as a server with OAuth; colibrì has an MCP server.
- Artifacts, the owner's pages, ten interface languages (colibrì: seven), LAN users, signed self-updates, backups.
- A wider OpenAI-compatible API: responses, embeddings, files, fine-tuning jobs, audio, videos.

## Plan

1. C2 Prometheus `/metrics` (off by default, local only) and C3 `/v1/images/edits`: built now.
2. C1a: ask the owner before fetching colibrì's source; then measure it against llama-server on Inkling-2-Mini and add
   the preset only if it wins somewhere (expected: models that do not fit in RAM, which CarlEgid cannot run today).
3. C4: a phase split in the monitor, after the merges of the pending branches.

## What we took into our llama.cpp backend

Measured on 2026-12-08 on this computer (RTX 3070 Laptop 8 GB, 61 GB RAM) with Inkling-2-Mini Q4_K_M, a looped MoE
(GGUF `inkling2_loop.loop.start` 6, `.loop.end` 18 exclusive, `.loop.count` 3: layers 6-17 run three times per token),
16k context, q8_0 KV cache:

| Server | Prompt tok/s | Generation tok/s | VRAM |
|---|---|---|---|
| llama-server, default load | does not start: a 7,840 MiB compute buffer | | |
| llama-server, every expert in RAM, `--no-op-offload` | 43.5 | 12 | 2.2 GB |
| llama-server, experts of loop layers 6-13 on the GPU, `--no-op-offload` | 55 | 20-22 | 7.15 GB |
| colibrì (its own CUDA kernels) | 132-141 | 18-22 | 5.2-7.4 GB |

colibrì's prompt speed comes from its own kernels and cannot be had by configuration; its generation speed can, and
two lessons went into `engine/llm/backends/llamacpp/`:

1. **Experts placed by benefit per byte** (`moe_placement.py`). A layer whose experts stay in RAM costs, per token,
   its active expert bytes read by the CPU times the number of times it runs, so a GPU byte is worth as many times
   as its layer runs. The backend reads the loop from the GGUF metadata and puts the loop layers' experts on the GPU
   first, naming the CPU layers with `--override-tensor blk\.(...)\.ffn_.*_exps\.=CPU`; an ordinary MoE runs every
   layer once and keeps the old rule exactly (`--n-cpu-moe N`, the first N layers in RAM).
2. **`--no-op-offload` when the op offload would not fit** (`profile.op_offload_args`, `llamacpp.op_offload: auto |
   on | off`). For a prompt batch llama.cpp copies RAM-resident experts to the GPU; a loop layer's copy is held until
   its last pass, so the compute buffer grows by every RAM-resident loop layer's experts (7,528 MiB for layers 6-17,
   plus the usual buffer: the 7,840 MiB that failed). In auto the flag is added only when those copies do not fit in
   what the plan leaves free; an ordinary MoE never needs it and its command line is unchanged.

The plan keeps CarlEgid's VRAM reserve (1 GB on 8 GB), so on this computer it places 6-7 loop layers on the GPU
rather than the 8 of the hand-made run. `scripts/bench/llamacpp_moe_placement.py` measures the planned command
against the old rule (with and without `--no-op-offload`) on one build and model, under the GPU lock; until it has
run, the gain of the planned placement over the old rule is expected from the table above, not measured.

## Strata, 2026-12-09

Strata (github.com/Niko1221/Strata, MIT) joined the engine selector on 2026-12-09 the way colibrì did
(`remote_models.strata`, port 8797, `<model>@strata`), with one difference: it gives its VRAM back on `POST /unload`
without stopping, so CarlEgid unloads a Strata it started instead of stopping it. Its comparison with CarlEgid is in
`docs/research/2026-12-09-strata-compared.md`.
