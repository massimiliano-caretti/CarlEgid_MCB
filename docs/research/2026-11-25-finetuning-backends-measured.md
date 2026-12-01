# Fine-tuning backends measured on this machine (TRK-0 / I213 A6) and CarlEgid's own Triton kernels (TRK-1)

Measured on 2026-11-25. The tools are `scripts/training/lora_backend_bench.py` (end to end) and `scripts/training/kernel_bench.py` (micro-benchmark). The result is `data/training/tuning.json`, which `training_backend: auto` reads (`scripts/training/lora_tuning.py`).

## Setup

| | |
|---|---|
| Machine | NVIDIA GeForce RTX 3070 Laptop GPU, 8 GB, compute capability 8.6, driver 580.178.04 |
| CarlEgid's training Python | `~/miniforge3/bin/python`: torch 2.11.0, transformers 5.15.0, peft 0.21.2, bitsandbytes 0.50.2, triton 3.6.0, liger-kernel 0.8.5 |
| Unsloth's Python | Unsloth Studio's env, used read-only: unsloth 2026.11.10, torch 2.11.0+cu128, transformers 5.5.4, peft 0.18.1 |
| Base model | Qwen3-1.7B, local Hugging Face folder |
| Method | QLoRA: NF4, double quantisation, bf16 compute |
| Adapter | rank 16, alpha 32, dropout 0, the seven projections |
| Training | AdamW at a constant lr 2e-4, gradient clipping at 1.0, bf16 autocast, gradient checkpointing |
| Data | 320 chat examples built offline from `docs/**/*.md` (`lora_bench_data.py`), tokenised once with the chat template, loss on the assistant turn only, fixed batches of 2 x up to 1024 tokens, the same token ids for every backend |
| Steps | 3 warm-up steps, then 15 measured steps |
| Seed | 42. The LoRA A matrices are re-initialised from that seed by module name and B is set to 0, so all loaders start from the same adapter. |

About the base model: `~/00_MODELLI_LLM` holds only GGUF chat models (qwen3.5-4b and 9b are Ollama blobs), and its Hugging Face cache entries for Qwen3-1.7B and SmolLM2 are empty. The smallest local HF-format chat model that every backend loads is the Qwen3-1.7B folder of the LLM++_MCB fixtures. It was read in place, not copied, and nothing was downloaded.

How each run was guarded:
- Before every run the bench checked `/api/chat-active/all` (empty for the whole session) and looked for a busy ComfyUI on the GPU (none was running).
- It asked CarlEgid to free its idle models with `POST /api/system/release`. CarlEgid's Ollama model went out of VRAM; Ollama itself and ComfyUI were not touched.
- Every backend runs in a fresh process.
- Each run starts from the same GPU temperature: the bench waits until the GPU is at or below 67 °C.
- The thermal ladder of the training guard applies. Measured against the 98 °C slowdown temperature, the bench pauses at 93 °C and stops a run at 96 °C. Neither threshold was reached: the peak was 89 °C.

## End-to-end results (the numbers in tuning.json)

- **Loss diff** is the largest absolute difference from the peft reference over all 18 steps. The tolerance is 0.05.
- **Peak** is the torch peak allocated memory; **smi** is the process peak seen by nvidia-smi, CUDA context included.
- **SM clock** is the median MHz while the GPU was busy.

| Backend | Python | Tokens/s | Median step | Peak MB | smi MB | Loss diff | SM clock |
|---|---|---:|---:|---:|---:|---:|---:|
| peft (plain reference) | CarlEgid | 847 | 1.302 s | 6718 | 7600 | 0 | 1500 |
| carlegid (chunked PyTorch loss) | CarlEgid | 574 | 1.873 s | 3297 | 4180 | 0.0033 | 1425 |
| liger (Trainer's use_liger_kernel) | CarlEgid | 588 | 1.771 s | 3260 | 4140 | 0.0020 | 1470 |
| unsloth | Unsloth Studio | **1626** | **0.679 s** | **1828** | **2382** | 0.0055 | 1395 |
| carlegid_triton, 4 kernels, fp32 norms and embeddings (peft's precision) | CarlEgid | 933 | 1.164 s | 3326 | 4446 | 0.0040 | 1410 |
| carlegid_triton, 4 kernels, bf16 norms and embeddings (Unsloth's precision) | CarlEgid | 1134 | 0.989 s | 1939 | 2882 | 0.0327 | 1455 |
| carlegid_triton as shipped: kernels OFF, bf16 norms and embeddings | CarlEgid | 913 | 1.202 s | 1993 | 2700 | 0.0316 | 1395 |

What the table says:

1. **Unsloth is the fastest here by far.**
   - It runs at 1.92x peft and 2.8x Liger.
   - It uses the least memory: 1.8 GB peak.
   - Its loss stays within 0.0055 of peft.
2. **CarlEgid's current path (`carlegid`) is 32% slower than plain peft**, although it halves the VRAM (3.3 vs 6.7 GB).
   - The cause is its chunked PyTorch loss.
   - Under autocast, PyTorch casts the head's weight again for every chunk.
   - Every row, prompt and padding included, goes through the head.
3. **Liger through the Trainer is also slower than plain peft on this QLoRA setup** (588 tokens/s), with the same memory saving.
4. **CarlEgid's four kernels at peft's precision** reach 933 tokens/s.
   - That is +10% over peft, +59% over Liger and +63% over the current carlegid path.
   - The loss stays equal (0.004), and memory stays at the carlegid level.
5. **Keeping the norms and embeddings in bf16** skips peft's `prepare_model_for_kbit_training` fp32 copy, as Unsloth does. It is worth +22% on top: 933 to 1134 tokens/s, and -1.4 GB.
   - It moves the loss curve by up to 0.032. The largest gap is at step 1, and it shrinks to about 0.005 by step 15.
   - Most of that gap comes from bf16 gradients in the residual stream, not from the kernels: the no-kernel bf16 run moves it by 0.0316 too.
   - It is inside the 0.05 tolerance, but it is about 8 times Unsloth's difference.

### The keep rule and what auto does now

*Superseded the same day by the owner's decisions and the second round below: carlegid_triton now runs nine of
CarlEgid's own steps, is faster than Unsloth here with less VRAM, and is what `auto` picks.*

The rule for TRK-1: a kernel is kept only if it beats both Liger and Unsloth end to end at the same precision.
- All four kernels beat Liger at both precisions.
- None of them beats Unsloth: 1134 against 1626 tokens/s at bf16.
- So all four are **OFF** in `carlegid_kernels/registry.py`, with their numbers. The code stays.

What `training_backend: auto` reads from tuning.json on this machine, in CarlEgid's Python:
- It picks **carlegid_triton as shipped**: no kernels, bf16 norms and embeddings, 913 tokens/s. That is the fastest backend in that Python at an equal loss within the tolerance, 8% faster than peft with 30% of its VRAM.
- Its notes name Unsloth: faster at 1626 tokens/s, in another Python, with the `--python ... --backend unsloth` flags to use it.
- Its notes also name the two faster carlegid_triton setups: the four kernels at 1134 and 933 tokens/s.

### First pass, kept for the record (do not use these numbers)

The first pass ran 25 measured steps with no cool-down between runs.

| Backend | Tokens/s | Median step | Peak MB |
|---|---:|---:|---:|
| peft | 825 | 1.256 s | 6718 |
| carlegid | 499 | 1.853 s | 3297 |
| liger | 410 | 2.167 s | 3260 |
| unsloth | 1177 | 0.799 s | 1828 |

These runs are biased:
- The laptop GPU sat at its 87 °C target and the later runs got a lower clock. A per-kernel ablation measured right after, from a hot GPU, got slower with every run whatever the kernel. That is why every final run starts from 67 °C and records its SM clock.
- An earlier SwiGLU with an autotuner keyed on the element count re-tuned at every new batch width and cost about a third of the speed. SwiGLU now uses a fixed block size.

## Micro-benchmark (kernel_bench.py)

The shapes are those of Qwen3-1.7B with 2048 tokens, in bf16. Each time is forward plus backward, as the median of `triton.testing.do_bench`; the peak is the extra memory.

| Kernel | CarlEgid | Liger | PyTorch | Notes |
|---|---:|---:|---:|---|
| linear + cross-entropy (vocabulary 151936, a quarter of the rows unlabelled) | **82 ms**, 88 MB | 242 ms, 17 MB | 125 ms, 3564 MB (full logits) | CarlEgid's chunked PyTorch loss: 239 ms, 92 MB |
| RMSNorm (2048 wide) | **0.146 ms** | 0.180 ms | 1.68 ms | same 24 MB as Liger |
| RoPE (16 q + 8 k heads, 128 wide, transposed views) | 0.196 ms | 0.195 ms | 1.22 ms | Liger writes in place: 12 MB vs 36 MB |
| SwiGLU (6144 wide) | 0.662 ms | 0.662 ms | 1.16 ms | the patched MLP writes the gradients over g and u, like Liger |

Where the time goes in each kernel:
- **Cross-entropy:** the speed comes from three things:
  - only the labelled rows go through the head;
  - the head's weight is cast once per step;
  - one Triton pass per row computes the online log-sum-exp and writes the gradient in place of the bf16 logits.
- **RMSNorm:** narrow rows, such as Qwen3's per-head q and k norms, are packed several to a program.
- **RoPE and SwiGLU:** both are bandwidth-bound, so they tie with Liger.

## The kernels (scripts/training/carlegid_kernels/, written from scratch)

Each kernel:
- was derived from the maths of the operation;
- was written without reading or copying the code of Liger or Unsloth (the owner's original-not-copied rule);
- has autotuned block sizes where the tuning key is stable;
- falls back to pure PyTorch without Triton, without a CUDA or ROCm tensor, or with `CARLEGID_KERNELS=fallback`.

`patch.py` switches the kernels on only for the Llama, Qwen2, Qwen3 and Mistral families.

The tests compare each kernel with its PyTorch reference:
- `test_carlegid_kernels.py` checks the forward and every gradient in fp32 and bf16, odd sizes and strided views included.
- `test_carlegid_kernels_patch.py` runs whole tiny Llama and Qwen2 models with PEFT. With the kernels the loss is within 1e-4 and the LoRA gradients within 1e-4 / 1e-3, on the CPU fallback and on the GPU.

## TRK-1, second round: beating Unsloth on every axis

The owner's decisions of 2026-11-25:
1. the four kernels ON in carlegid_triton (1275 tokens/s when re-measured, its own commit);
2. beat Unsloth on every axis at once, at the TRK-0 settings: tokens/s above 1626, peak VRAM below 1828 MB (torch)
   and 2382 MB (nvidia-smi), a loss at least as faithful, and precision never traded for speed.

### A better yardstick for the loss

The plain peft run is itself a bf16 run. To see which backend computes the right numbers, the same 18 steps were
run once in fp32 everywhere (QLoRA compute dtype fp32, no autocast, no TF32): the **fp32 reference** below.

- peft is up to **0.0071** away from it (step 2), Unsloth **0.0068** (step 1).
- So a backend that computes more exactly than peft cannot stay within 0.0055 of peft at step 2: being closer to
  the fp32 reference moves it away from peft. Both distances are reported; the fp32 one says who is more exact.
- The flash-attention backward adds its atomics: two runs of the same backend differ by up to ~0.002.

### What each step changed (end to end, each run from 67 °C)

| carlegid_triton | Tokens/s | SM MHz | Peak MB | smi MB | vs peft | vs fp32 |
|---|---:|---:|---:|---:|---:|---:|
| the four kernels, bf16 residual (decision 1) | 1275 | 1575 | 1939 | 2882 | 0.032 | 0.039 |
| + fp32_residual (peft's precision, bf16 storage) | 937 | 1410 | 2321 | 3002 | 0.0053 | 0.0094 |
| + varlen | 1072 | 1455 | 2236 | 2980 | 0.0046 | 0.0044 |
| + qlora_linear | 1489 | 1530 | 2138 | 2984 | 0.0077 | 0.0060 |
| + qlora_mlp | 1465 | 1440 | 2131 | 2984 | 0.0084 | 0.0066 |
| + qlora_qkv | 1531 | 1515 | 2127 | 2982 | 0.0063 | 0.0057 |
| + offload | 1491 | 1470 | 1819 | 4662 | 0.0073 | 0.0059 |
| the same with the bf16 residual | 1602 | 1455 | 1759 | 3862 | 0.0040 | 0.0038 |
| + the MLP's down GEMM skipped in the recomputation | 1809 | 1545 | 1759 | 2902 | 0.0053 | 0.0029 |
| + the same with the fp32 residual | 1665 | 1560 | 1816 | 3002 | 0.0062 | 0.0053 |
| + lean load, our autotune timing (**as shipped**) | 1567 / 1792 | 1320 / 1425 | 1759 | 2358 / 2350 | 0.0059 / 0.0075 | 0.0038 / 0.0046 |

The offload rows with a high smi were measured before the fix that allocates the returning tensors on the compute
stream (a side-stream pool had grown the reserved VRAM).

### Head to head (same session, alternating, from 67 °C)

| | Tokens/s (runs) | SM MHz | Peak MB | Reserved MB | smi MB | vs peft | vs fp32 |
|---|---|---:|---:|---:|---:|---:|---:|
| unsloth | 1626 / 1628 / 1661 | 1395-1410 | 1828 | 1954 | 2382 | 0.0055 | 0.0068 |
| carlegid_triton as shipped | 1567 / 1674 / 1701 / 1792 | 1320-1485 | **1759** | **1914** | **2350-2358** | 0.0059-0.0075 | **0.0038-0.0049** |
| peft (the reference) | 767 / 847 | 1455-1500 | 6718 | 7414 | 7600 | 0 | 0.0071 |

- **Speed:** above Unsloth in 3 of the 4 runs and at the median (about +4%). Per MHz of SM clock, faster in every
  run (1.19-1.26 tokens/s per MHz against 1.16-1.18). The one slower run had the GPU at 1320 MHz. The laptop's clock
  moves by ±7% from run to run at the same starting temperature, so the margin is real but not large.
- **VRAM:** below Unsloth on every measure: torch peak -69 MB, reserved -40 MB, nvidia-smi -24 to -32 MB.
- **Loss:** closer to the fp32 reference than Unsloth and than peft itself (0.0038-0.0049 against 0.0068 and
  0.0071). Against peft it is 0.0059-0.0075, above Unsloth's 0.0055: that gap is peft's own error at step 2.

### What was built (scripts/training/carlegid_kernels/, written from the maths, nothing copied)

- **qlora_linear.py.** One autograd step per QLoRA projection.
  - The adapter product is made first; the base GEMM accumulates on it (cuBLAS beta = 1). There is no clone, no
    scale kernel and no add kernel.
  - The scale is folded into B. The 4-bit weight is dequantised with bitsandbytes' own kernel, never kept.
  - The adapter gradients come out of cuBLAS in fp32 (peft rounds them to bf16 first). This is why the fused run
    sits closer to the fp32 reference.
- **qlora_mlp.py.** The whole MLP in one step.
  - Gate and up are one GEMM against their weights dequantised side by side. Their adapters are one stacked A and a
    block-diagonal B.
  - `swiglu.halves_forward` / `halves_backward` read and write the two halves in place. The activation is not
    kept, and dx is one GEMM with K = 2I.
  - When HF's checkpointing recomputes a layer in the backward, the down projection's GEMM is skipped. Nothing reads
    its output there, so the recomputation does a quarter less GEMM work. This is the biggest single gain (+8-13%),
    and it is exact. It is only marked for the stock Llama / Qwen / Mistral decoder layer, where the MLP is the last
    op that saves tensors.
- **qlora_qkv.py.** q, k and v as one GEMM (N = Q + K + V) with one stacked adapter. dx is one GEMM with
  K = Q + K + V. The rest of the attention forward is the family's own code path, reproduced.
- **varlen.py.** Right-padded batches become one packed row of their real tokens, with labels shifted before
  packing, so every (token, next-token) pair is the padded batch's.
  - Attention runs per example with `torch.nn.attention.varlen.varlen_attn`, PyTorch's FlashAttention varlen
    kernel. Without it, PyTorch's SDPA runs once per example.
  - Masked memory-efficient attention cost 200 ms a step; this costs 34 ms. The padding (13.5% of the tokens here)
    is never computed.
  - A batch that is not right-padded is never packed. Evaluation and generation calls keep transformers' SDPA.
- **offload.py.** The step's large saved activations (each layer's checkpointed input, the head's gradient) go to
  pinned CPU memory during the forward and come back for the backward.
  - The copies run on a side stream, and the previous layer's input is prefetched.
  - A freed tensor's reused address is never taken for a second save.
  - It saves the checkpoint memory (about 200 MB here) and costs about 2.6% of speed.
- **fp32_residual.** The embedding output in fp32 makes the residual stream and its gradient fp32, as in peft's
  preparation, without the fp32 copy of the weights.
  - It cut the drift of the plain kernels from 0.032 to 0.005.
  - Once the fused steps were in, the bf16 residual was both closer to the fp32 reference and 8-12% faster, so it
    is **OFF**. The code stays.
  - With it, o_proj and down give their output in fp32 straight from the accumulator (`carlegid_wide_output`).
- **Memory hygiene.**
  - carlegid_triton's QLoRA load skips transformers' allocator warm-up (`lora_worker._from_pretrained`): it reserves
    about the bf16 model size, which stays reserved, and it frees what loading left cached.
  - The autotuned kernels time their candidates with `runtime.bench`, which flushes the L2 with twice this GPU's L2
    size instead of Triton's fixed 256 MB buffer. That buffer stayed reserved for the whole run: -100 MB reserved,
    and the first step takes 1.7 s instead of 13 s.

Measured and not kept:
- `torch.cuda.empty_cache()` before every step: -100 to -200 MB reserved but -12% speed.
- Gradient buffers kept across steps: no change in reserved.
- Splitting the MLP's dx GEMM in two to halve its weight buffer: -24 MB at the peak, but the GEMM is 16% slower.

Tests:
- `test_carlegid_kernels_qlora.py` (CPU and CUDA): the fused projection, MLP and q / k / v against the peft
  layers, in bf16 and with fp32 inputs, odd token counts, with bias, through whole tiny 4-bit Llama and Qwen3
  models, with and without checkpointing; the fp32 output; the uncovered cases going to the original forward.
- `test_carlegid_kernels_patch.py`: packing (pairs, positions, lengths), right-padded batches of three lengths
  exact against the padded model, left padding never packed, the varlen kernel against SDPA example by example
  (CUDA), offloaded activations giving the same loss and gradients (CUDA).

GPU time of this round: about 60 minutes, every run guarded by the empty chat list, CarlEgid's release of its
models, and the 67 °C start (peak 89 °C).

## Left (TRK-1)

- A ROCm, XPU or Mac run. The fallbacks are tested on the CPU only.
- A fused dequantise + GEMM in Triton was not built. The bitsandbytes dequantisation costs 35 ms of a ~600 ms step,
  and cuBLAS runs the GEMMs at 23-27 TFLOPS. A Triton GEMM would have to match that to gain at most 5%.
- The remaining time is the base GEMMs (about 560 of 600 ms). Beyond this point, the next gain is fewer GEMMs: a
  checkpointing policy that keeps the gate / up output on the CPU to skip that recomputation, at about 1.2 GB a step
  over PCIe.
- GeGLU.

## T55: re-measure of G:001.0619 (2026-12-01)

Status: not completed, superseded by the plan `eval/plans/t55-finetune.yaml` (see the last subsection). The
target below is kept as it was committed.

### Pre-registered target (written and committed before the runs)

Setup: the TRK-0 settings above (Qwen3-1.7B, QLoRA rank 16, 1,024 x 2 tokens, seed 42, the same tokenised batches
file as the 2026-11-30 runs, 3 warm-up + 15 measured steps, dropout 0). Own backend = `carlegid_triton` as
shipped (the kept kernels), every layer recomputed (`--full-layers 0`), as Unsloth does. Unsloth is not run again
(it lives in Unsloth Studio's Python, which is not touched; clean room): its row is the best figure documented on
this machine, 2026-11-30, same batches: **1,790 tokens/s, 1,828 MB torch peak, 2,382 MB nvidia-smi**.

The own backend passes when all four hold:
1. **Speed:** the better of its two runs (alternate order, each from the same GPU temperature) is >= 1,790
   tokens/s, i.e. >= 1.0x Unsloth. Tokens per MHz of SM clock is reported beside it, because the laptop clock moves
   by about 7% from run to run.
2. **Memory:** torch peak <= 1,828 MB and nvidia-smi peak <= 2,382 MB in both runs.
3. **Loss:** the largest per-step difference from the same-session peft run is within the bench tolerance (0.05)
   in both runs.
4. **Against the others in the same session:** faster than peft, liger and carlegid, with a lower torch peak.

Method correction, made after the first own run and before any other (the target above is unchanged): the
2026-11-30 Unsloth figure was measured with **25** measured steps (24,853 trained tokens), not 15. The first 15
batches are longer than the 25-batch average (18,488 tokens in 15 steps), so a 15-step run is not the same work.
Every run below uses 3 + 25 steps, as on 2026-11-30. The one 15-step run is reported apart. Each run starts from
68 °C (the card did not cool to 60 °C between the other jobs sharing it); the SM clock is reported beside it.

### What happened, and the plan that replaces this target (2026-12-01, afternoon)

- Only one run of this re-measure finished, and it does not count: `carlegid_triton` as shipped at G:001.0619,
  **15** measured steps, no peft in the session, the GPU reaching 85 °C: 1,559 tokens/s, torch peak 4,400 MB
  (2,688 MB of it the cache of dequantised weights), nvidia-smi 5,120 MB, SM 1,470 MHz. The 25-step runs that
  followed never started training: the card, shared with other jobs, did not cool to 68 °C within the 10-minute
  GPU session.
- That run showed a flaw in the target above: the weight cache added in G:001.0619 fills the VRAM the step leaves
  idle, by design (it is given back first on out-of-memory). A peak taken with the cache on measures the cache,
  not the engine, so criterion 2 cannot be met by the shipped default on any card with free VRAM.
- The target is therefore replaced, after that run was seen, by a new pre-registered plan,
  `eval/plans/t55-finetune.yaml` (its row in `eval/REPRODUCE.md`). It adds a cache-off arm (`--kernels` naming
  every kept kernel except `dequant_cache`) and scores BOTH arms against the same thresholds (the as-shipped arm is
  reported as it is, a memory miss included); it keeps 3 + 25 steps, the 2026-11-30 batches file, two runs in
  alternate order from 68 °C, the per-MHz rate beside each speed, and the loss against the same-session peft run.
  Unsloth runs in the same session through `--unsloth-python` as a black box when possible; otherwise the
  2026-11-30 figure above is the reference, and the result says so.
- The numbers recorded before the plan (TRK-0, the TRK-1 ablation and head-to-head, the 2026-11-30 head-to-head)
  are transcribed in `eval/results/t55-finetune/2026-11-30-recorded.json`, marked not pre-registered. Scored
  afterwards against the plan's thresholds, the 2026-11-30 head-to-head (an engine without the cache) is a speed tie,
  0.9989x Unsloth's better run (0.1% under the 1.0 threshold, inside the 7% clock band), torch peak 0.958x, nvidia-smi
  0.985x, loss within 0.017 of peft. It supports no claim (docs/CLAIMS.md): the rerun under the plan does.
