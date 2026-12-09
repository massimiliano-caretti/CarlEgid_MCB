# Strata compared with CarlEgid (2026-12-09)

Strata (github.com/Niko1221/Strata, MIT) is a local inference engine for large Mixture-of-Experts models on consumer
hardware. It ships a desktop app (Tauri shell, Node host, web UI), a terminal app (`strata`) and its own C++ engines
(CUDA, HIP, SYCL, Metal). Its server speaks the OpenAI (Chat Completions, Responses) and Anthropic protocols.

**Sources read:** README, AGENTS.md, docs/AI_REFERENCE.md, docs/HOW_IT_WORKS.md, docs/DETAILS.md, docs/MODELS.md, the
v0.2.29 release files, and install.sh (read before it ran).

**What is on this computer:**
- The Terminal 0.1.78 was installed on 2026-12-09 with the owner's OK. Its home is `~/strata`, and the install ran
  with `STRATA_DATA_DIR=~/strata`.
- Its engines go to the per-user folder `~/.local/share/strata/components`.
- The Inkling-2-Mini SQ-10 pack (10.5 GB, with the DFlash 2 drafter) was downloaded to `~/strata/models`.
- The shared models folder is only read. `strata scan` says the owner's `Inkling-2-Mini.gguf` (bartowski Q4_K_M) and
  `Qwen3.6-35B-A3B-UD-IQ4_XS.gguf` are "ready to start" where they are, as custom builds.

**Every Strata number below is the project's own claim.** Nothing has been measured here yet.

## What Strata has that CarlEgid lacks

| # | Strata | CarlEgid today | Worth doing? |
|---|---|---|---|
| S1 | **A GPU expert cache that learns.** The experts the model asks for most stay in VRAM, expert by expert. The cache adapts to the conversation, and the profile it learned is saved across restarts (`expert_profile_save`). | A per-layer placement decided once at start (`llamacpp/moe_placement.py`: loop layers first, then llama.cpp's `--n-cpu-moe` order). | Only through Strata as an engine (S14). Doing it ourselves means writing our own engine. |
| S2 | **CPU and GPU compute experts at the same time.** The CPU computes the experts the GPU does not hold, in place (AVX-512 / AVX2), while the GPU computes the cached ones. | llama.cpp computes RAM-resident experts on the CPU in their layer's turn. | As S1. |
| S3 | **Fast prompt reading.** Prompts are read in chunks of up to 8,192 tokens. The next layer's experts stream over PCIe while the current layer's attention runs. Claimed rate: 1,300-2,200 prompt tok/s on an RTX 5070 12 GB. | llama.cpp's op offload copies RAM experts to the GPU for a batch. Measured here on Inkling: 55 prompt tok/s (colibrì comparison). | As S1. Measure it (plan 3). |
| S4 | **Long contexts on a small card.** From 64K, only the most-read part of the KV cache stays in VRAM and the rest streams from RAM, up to 262K on 12 GB. | The whole KV cache is in VRAM, or in RAM with `--no-kv-offload`. | As S1. |
| S5 | **Elastic VRAM** (opt-in, one NVIDIA card). `POST /v1/vram` gives back 512 MiB segments of the expert cache while the server keeps answering, more slowly. `POST /unload` frees everything and keeps the server up. | CarlEgid can only yield or stop a whole server. | Partly. The Strata engine (S14) gives the GPU back with `POST /unload`. Segment shrinking stays inside Strata. |
| S6 | **DFlash 2 drafter for Inkling-2-Mini.** A block-diffusion drafter (0.55 GB). At the first start of a placement it is measured on a mix of code and chat, and kept only where it is at least 10% faster. | llama.cpp b13043 (installed here) has `--spec-type draft-dflash2`, with Inkling support since PR #33073 (2026-11-26). CarlEgid uses MTP, n-gram lookup or a draft model, but has no DFlash 2 file and no "keep it only if it pays" rule. | Yes. A DFlash 2 GGUF of the drafter exists (maternion/Inkling-2-Mini-DFlash2-GGUF, Q8_0 538 MB, Apache-2.0); downloading it needs the owner's OK. The rule goes into the calibration for every drafter. |
| S7 | **Models CarlEgid cannot run today.** Qwen3.8-Flash-Next (24,576 experts plus a 29 GB n-gram table read from the SSD), Tencent Hy4-Flash, and Strata's own `.strata` packs (SQ-10/15/20). | — | Through Strata as an engine (S14). Each download is asked for with its size and licence. |
| S8 | **Desktop installers and an update feed.** One installer per system (Windows `.exe`, Linux AppImage, Mac `.dmg`). On first start the app downloads the engine for the graphics card. The update feed is signed. | Install scripts: Linux `.desktop` and autostart, macOS `.command` and LaunchAgent, Windows shortcuts, `bootstrap.ps1`, winget and Homebrew templates, and Docker compose for NVIDIA, ROCm and Intel. `llamacpp/builds.py` finds the llama.cpp builds present and never downloads one: it names the official download location instead. | Partly. Add a first-start download of the matching official llama.cpp release (the owner's click, checksum checked) and a Linux AppImage. Windows and Mac installers need build machines (GitHub Actions) and the release signing key (SEC-4). **Done (STR-1):** the official build for this card is offered in the installer's ONE plan (`scripts/install/llamacpp_step.py`, with its size and MIT licence, fetched after the ONE question; `--no-llamacpp` skips it) and in the first-run guide and Settings > Models (button, size, confirmation, `POST /api/llamacpp/update`). Never without confirmation, never over a build in use; models are never downloaded. The AppImage and the installers are still to do. |
| S9 | **Engines and guides per hardware.** AMD per generation (RX 6000, RX 7900, RX 9070, Strix Halo), Intel Arc (SYCL), Apple (Metal), DGX Spark (Linux ARM64), a split engine for several NVIDIA cards, and a measured GPU topology (`strata topo`). | `llamacpp/accelerators.py` detects NVIDIA, AMD, Intel and Apple and picks the build backend for each. AMD VRAM comes from sysfs and Apple's working-set limit is known; Intel VRAM is unknown. There is no multi-GPU split, and the unified memory of Strix Halo and DGX Spark is not read. | Partly, and tested with fakes only: this computer has one NVIDIA card, and the owner has no Mac and no AMD card. **Done (STR-2), with fakes:** `llamacpp/gpu_cards.py` reads every card (AMD VRAM + GTT for APUs such as Strix Halo, Intel xe / i915 / `xpu-smi`, DGX Spark's unified memory as a share of the RAM, Apple), the Linux and Windows ARM64 builds are offered, and two or more NVIDIA cards get `--split-mode layer --tensor-split <free MB> --main-gpu` (`llamacpp/gpu_split.py`, only with flags the build lists). Residency counts every card; Settings > Models and Live metrics show each one. The single-NVIDIA command line is unchanged. Not run on real AMD, Intel, Apple, DGX Spark or multi-GPU hardware. |
| S10 | **A live terminal monitor.** `strata monitor` shows speed, memory and recent requests, with `--once` and `--json`. | The web UI's monitor; `carlegid chat` and `carlegid ask` in the terminal. | Yes: `carlegid monitor`. |
| S11 | **A real connection check.** `strata connect <app> --check` sends one prompt and one tool call the way that app sends them. | `client_configs.probe()` asks `/v1/models` only. | Yes, small. **Done (STR-3):** "Check this client" in Settings > Integrations and `carlegid connect <client> --check` send one short prompt and one tool call with the client's protocol (Chat Completions, Responses, Anthropic Messages) and report answered, well formed and latency per step (`engine/integrations/client_check.py`, docs/CLIENTS.md). |
| S12 | **vLLM-compatible metrics.** Prometheus metrics use vLLM's names, and Grafana and Prometheus files are ready to use. | `GET /metrics` with CarlEgid's own names. | Small, optional. |
| S13 | **Public benchmarks.** A benchmark protocol, results sent in by users, and a paper. | A private bench archive. | No for now. |
| S14 | — | — | **Strata as one more engine of the selector**, like colibrì: `remote_models.strata`, loopback port 8797, started with `strata serve --profile <run config> --offline`, measured by the calibration. |

## What CarlEgid already has like Strata

- OpenAI Chat Completions, Responses and Anthropic Messages under `/v1`, with ready configurations for the coding
  clients.
- An API request monitor and Prometheus `/metrics`.
- llama-server slots saved across restarts.
- Remote access with a key, an idle stop, and starting a server on demand.
- MTP and prompt-lookup speculation chosen by the kind of turn.
- MCP as a client and as a server.

## What CarlEgid has that Strata lacks

- **Training:** LoRA / QLoRA on its own engine, DPO / SimPO, and export.
- **RAG** over the owner's documents.
- **Coding:** a coding agent with a sandbox, patch control and a coding benchmark; custom agents.
- **Media:** speech, music, image and video generation.
- **The rest:** the Arena, artifacts, MCP with OAuth, LAN users, backups, and ten interface languages.

## Measured on this computer (2026-12-09)

**Setup:**
- RTX 3070 Laptop 8 GB and 61 GB of RAM. Another program held 0.6 GB of VRAM throughout.
- Model: Inkling-2-Mini.
- Method: one server at a time, under the GPU lock. Each prompt (chat, code, code edit, a 5,385-token document) was
  warmed up once and then run 3 times at temperature 0, with up to 384 generated tokens. The tables give the median.
- Speed is counted by the client: generated tokens per second after the first token.
- Prompt reading was not measured. The warm-up cached each prompt, so the times to first token (0.3-0.6 s
  everywhere) only show the cached path.
- Raw rows: `~/CarlEgid_staging/bench_archive/2026-12-09/strata_ab/`. Script: `engine_ab.py` beside it.

**Generated tokens per second:**

| Server | File | VRAM | chat | code | code edit | long doc |
|---|---|---|---|---|---|---|
| llama-server b13043, CarlEgid's MoE plan (loop layers 12-17 on the GPU) | owner's Q4_K_M | 6.5 GB | 17.3 | 17.1 | 16.6 | 16.6 |
| the same, one loop layer fewer on the GPU | owner's Q4_K_M | 5.9 GB | 16.5 | 16.7 | 16.7 | 16.2 |
| the same plus DFlash 2 (`--spec-type draft-dflash2`, Q8_0 drafter) | owner's Q4_K_M | 7.4 GB | 11.3 | 19.1 | 20.2 | 16.5 |
| Strata 0.1.73 (strata-inkling), no drafter | **owner's Q4_K_M (same weights)** | 5.7 GB | **24.5** | **21.2** | **21.1** | **21.7** |
| Strata 0.1.73, SQ-10 pack (DFlash 2 left out by Strata, see below) | SQ-10, another quantisation | 7.1 GB | 30.5 | 26.1 | 26.6 | 28.0 |

**What this says:**
- **On the same weights**, Strata generates 23-42% faster than CarlEgid's llama-server and uses 0.8 GB less VRAM.
  This is S1-S2 at work: the learning expert cache, and the CPU and GPU computing at the same time.
- **The SQ-10 pack** is 50-75% faster still, but it is another file. Its answers can differ, so the engine selector
  shows it as "another file" and never as the same model.
- **DFlash 2 on llama-server** has a drafter acceptance of 0.60-0.64 on code. It pays on code (+12%) and code edits
  (+22%), costs chat 35% (acceptance 0.28) and leaves long documents unchanged (0.51). Hence the per-kind 10% rule.
- **Strata left DFlash 2 out by itself** on this card: "it would move part of the model off the card (the experts need
  8.0 GiB, 2.9 GiB fit with the drafter's 1217 MiB, 4.1 GiB without it)". This is the same lesson: on 8 GB, a drafter
  that costs experts' room can lose more than it gains.
- **Answer lengths differ.** Strata's runs stopped earlier on some prompts (176-274 tokens against 384), because each
  server applies the chat template and thinking defaults its own way. The speeds stay comparable; the answers are not
  compared here.

## Plan

1. S14 (Strata as an engine) and S10 (`carlegid monitor`): built. Strata is off by default; with
   `remote_models.strata` set, the calibration measures it and proposes it where it is faster.
2. **Measured** (above). Still to measure:
   - prompt reading with a cold cache;
   - Strata on `Qwen3.6-35B-A3B-UD-IQ4_XS.gguf`.
3. S6: llama-server with the DFlash 2 GGUF, after the owner's OK for the download. Then the calibration rule that keeps a
   drafter only where it is measured at least 10% faster.
4. S8: the first-start llama.cpp download is built (STR-1). Still to do: a Linux AppImage. The Windows and Mac
   installers wait for the owner's decision on build machines and signing.
5. S9 and S11 are built (STR-2, tested with fakes where the hardware is missing; STR-3). S12 came with the Live
   metrics page (vLLM metric names, Grafana and Prometheus files in docs/monitoring/).
