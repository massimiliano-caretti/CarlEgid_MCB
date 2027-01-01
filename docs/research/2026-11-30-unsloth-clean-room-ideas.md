# Why Unsloth's text LoRA / QLoRA training is fast, lean and stable: ideas only

Clean-room reader notes. They hold ideas, numbers and design choices only: no code, no pseudo-code, and no names
taken from the studied code. Studied build: unsloth 2026.11.10 and unsloth_zoo 2026.11.10 (site-packages of the
local Studio environment). Target case: Qwen3-1.7B, QLoRA r16, seq 1024 x batch 2, RTX 3070 Laptop (sm_86, 8 GB).

Status tags are measured against the writer's engine as described in the brief:
HAVE = already there; PARTIAL = there in part, or worth checking; MISSING = not there.
"Licence / source" is for the licence audit only. The writer should not open those files.

**The writer's check against CarlEgid's code (2026-11-30), and what was done** (results:
docs/research/2026-11-30-training-engine-measured.md):
- 3.1 (the loss gradient made in the forward, no logits recompute), 3.2 (only labelled rows through the head) and
  1.1 (the adapter product first, the base GEMM accumulating on it): already HAVE in carlegid_kernels/.
- 5.3 "beyond Unsloth" (layers left un-checkpointed when the free VRAM holds them): built, on by default.
- 7.3 "do better" (NaN / inf step guard): built (lora_finite.py).
- Not in these notes and found on the way: CarlEgid's fused QLoRA steps fell back to peft's layers whenever LoRA dropout
  was on, the worker's default (0.05); dropout now runs inside them without a stored mask.

## 0. Context that changes how to read the numbers

- **Rough budget for one step (my own estimate, not measured).** Qwen3-1.7B has about 1.41 B parameters in its
  linear layers, 28 layers and a 151936 x 2048 tied head. With per-layer checkpointing (forward, replay, backward
  dX; no base dW) that is about 6 x 1.41 GFLOP per token, plus about 1.9 GFLOP per token for the head (logits plus
  dX), so about 21 TFLOP per 2048-token step. At about 1690 tok/s a step takes about 1.21 s, which is about
  17 TFLOPS. The 3070 Laptop gives roughly 30 to 35 TFLOPS for bf16 with fp32 accumulation. So the GPU is about
  50 to 55 % busy with useful matrix work, and about 45 % of the step is overhead: dequantisation, small LoRA
  GEMMs, norms, attention, kernel launches and memory traffic. The gains below come out of that 45 %.
- **sm_86 is not in most of Unsloth's tuned tables.** These cover the CE chunk width and warps, NF4 launch configs,
  the padding cost model, the saved-attention thresholds and the RMSNorm warps, all measured on T4, A100, L4,
  H100, B200 and sm_120. On the 3070 Laptop, Unsloth runs untuned defaults, so a writer who tunes for sm_86 can
  beat it there.
- **Benchmark trap: packing is on by default.** For text SFT Unsloth packs documents into full rows, with no
  attention between documents. Compare tok/s on *real* (non-pad) tokens and on the same masked-label fraction.
  Otherwise one side counts padding or prompt tokens the other skips.

---

## 1. Speed: the LoRA / QLoRA linear path

### 1.1 LoRA-first accumulation in the GEMM epilogue (forward and backward dX)
- **What:** the usual order runs the base GEMM to the output, then adds the low-rank term in a second
  read-modify-write pass over the whole output. Unsloth reverses it. It first writes scale times (X times A-transpose) times B-transpose into a
  fresh output buffer (an addmm with beta 0, so the buffer is never zero-filled). Then it runs the base GEMM with
  beta = 1 into the same buffer, so cuBLAS reads the rank-r term in the epilogue of a GEMM that is compute-bound
  anyway. The backward does the same for dX: dX starts as the rank-r term scale times (dY times B) times A, and the base dgrad
  GEMM (dY times W) accumulates onto it.
- **Why it helps:** it removes one full pass over a [tokens x out_features] tensor (read plus write) and one launch
  per projection, in the forward, the replay and the backward.
- **Conditions:** only for bf16 or fp32 compute. With fp16 the rank-r term, rounded on its own, can overflow, so the
  old order is kept. The weight must be dequantised to exactly the compute dtype, because a fused addmm does not
  autocast. The output buffer must not alias any operand. The forward and backward of one module must take the
  same order, so the choice is recorded in the forward and reused in the backward.
- **Expected gain:** at 2048 x 6144 bf16 the pass removed is about 50 MB of traffic, about 0.1 ms on this card.
  Over 7 projections x 28 layers x 3 passes that is about 40 to 60 ms per step, so **about 3 to 5 %**.
- **Status:** PARTIAL. The brief says "base + LoRA in one custom autograd step" but does not give the order.
  Check whether the adapter is added after the base GEMM.
- **Numerics risk:** low. The sum is formed in fp32 inside the GEMM epilogue and rounded once, which is slightly
  better than two roundings. Never use it with fp16.
- **Licence / source:** `unsloth/kernels/utils.py` and `unsloth/kernels/fast_lora.py` (Apache-2.0).

### 1.2 One down-projection GEMM for all adapters that read the same input (forward), and a shared LoRA backward
- **What:** gate and up read the same normed X, and so do q, k and v. Unsloth stacks their A matrices and runs one
  GEMM, X · [A_1; A_2; ...]ᵀ, then splits the [tokens x (r1 + r2 + ...)] result. In the backward of a group:
  - one GEMM of the stacked A rows with X-transpose serves every dB;
  - each dB = (A·Xᵀ)·dY, scaled, written into a fresh buffer with beta 0;
  - all dY·Bᵀ go into one [tokens x Σr] buffer, written as column slices with no concatenation copy;
  - one GEMM gives every dA as row blocks of one buffer;
  - one GEMM gives the whole rank-r part of dX, and then each base dgrad GEMM accumulates onto it (see 1.1).
- **Why it helps:** the rank-16 GEMMs are tiny, so their cost is launch latency and re-reading X. Grouping turns
  about 3 x 4 small GEMMs into about 4, and X is read once per group instead of once per adapter.
- **Expected gain:** **about 1 to 2 %** on a step bound by launches and latency. More with small batches.
- **Status:** PARTIAL. The writer already merges the base gate+up and q/k/v GEMMs, which Unsloth does *not* do: it
  still runs three separate base GEMMs for q/k/v and two for gate/up, with a dequant for each. So on the base side
  the writer is ahead. Check the adapter side: one GEMM for all A's, one for all dA's, one for the rank-r part of
  dX.
- **Numerics risk:** none. The same products, regrouped.
- **Licence / source:** `unsloth/kernels/fast_lora.py` (Apache-2.0).

### 1.3 dX written into the buffer of the saved input
- **What:** in the backward of the fused MLP and QKV steps, the dX result is written into the storage of the saved
  input X, which is no longer needed, instead of a new allocation. It is turned off when another op saved that same
  tensor for its own backward, for example a norm that saves its output, and in traced (compiled) code.
- **Why it helps:** one fewer [tokens x hidden] allocation per block backward, which lowers peak memory and
  allocator churn.
- **Status:** PARTIAL (unknown; check).
- **Numerics risk:** a silent corruption risk if any other consumer still needs X. Keep an explicit "this buffer
  is shared" flag.
- **Licence / source:** `unsloth/kernels/fast_lora.py` (Apache-2.0).

### 1.4 Single-launch NF4 dequantisation kernel, bit-exact with bitsandbytes
- **What:** bitsandbytes needs up to three launches for a double-quantised weight: decode the 8-bit absmax with its
  own nested scale, add the offset, then decode the nibbles. Unsloth replaces this with one Triton launch on the
  current stream. Details:
  - Each program handles a tile of whole quantisation blocks (rows of half-blocksize packed bytes). The scale of a
    block is decoded once per row and broadcast, not once per byte.
  - The 16-entry NF4 codebook stays in L1 or in registers. On newer Triton it is a register gather, on older
    Triton a cached load, and a select-tree variant is chosen per GPU. All variants give the same values.
  - On some GPUs the packed bytes load as 32-bit words, needing a byte count that is a multiple of 4 and rows
    aligned to words.
  - The weight stream and the output use "evict first" hints, so they pass through L2 without evicting useful
    lines, on the GPUs where this was measured to help.
  - Launch knobs (target bytes per program, warps, word loads, eviction, table mode) come from a small table keyed
    by compute capability and weight size. The default is about 256 / 1024 / 2048 target bytes per program, with
    2 / 2 / 4 warps, for weights under 64 KB, under 1 MB and larger.
  - Multiplications use a round-to-nearest intrinsic that is never contracted into an FMA, so the result matches
    the library bit for bit, flushing subnormals the same way.
  - If Triton fails to compile on an untested GPU, it switches to the library kernels for the rest of the run.
    Out-of-memory errors do not count as compile failures.
- **Why it helps:** fewer launches, and no intermediate fp32 absmax tensor written and read back.
- **Expected gain:** the dequant moves about 3.5 GB per full model pass, three passes per step. Saving the extra
  launches and the absmax round trip is worth **about 1 to 2 %**. It does not apply where the cache in 1.6 holds the
  weight.
- **Status:** MISSING. The writer uses bitsandbytes dequant.
- **Numerics risk:** none if it is bit-exact. Test against the library on random states, nested and flat.
- **Licence / source:** `unsloth/kernels/nf4.py` (AGPL-3.0); policy in `unsloth/kernels/utils.py` (Apache-2.0).

### 1.5 One reusable dequant scratch buffer per device
- **What:** in eager mode on the default stream, every 4-bit weight is dequantised into one per-device scratch
  buffer, grown to the largest weight and reused. Fresh outputs are used on other streams, under compile and during
  CUDA-graph capture.
- **Why it helps:** no allocator traffic for transient weights about 25 MB in size, and less fragmentation.
- **Expected gain:** small for speed (under 1 %), but it keeps the dense-weight transient at exactly one weight.
- **Status:** PARTIAL (check how the writer allocates its dequant output).
- **Numerics risk:** none. There is a stream-safety risk if it is reused across streams, which is why it is limited
  to the default stream.
- **Licence / source:** `unsloth/kernels/utils.py` (Apache-2.0).

### 1.6 VRAM-budgeted cache of dequantised base weights
- **What:** with layer checkpointing, each frozen NF4 weight is dequantised three times per micro-batch: forward,
  replay and backward. Decoding is deterministic, so keeping the 16-bit copy is exact. Unsloth keeps as many dense
  copies as fit in idle VRAM. The budget is the most delicate part:
  - It is measured only at a "safe point", right after each optimizer step, when activations are freed.
  - Room = free + (reserved but unused) - 2 x transient - margin. The transient is the largest step peak above
    resident memory seen so far. The margin is max(1 GiB, 5 % of the card).
  - The peak counter of the allocator is only read, never reset.
  - Nothing is cached before the first optimizer step.
  - Every 8th hit, free memory is read again, and the oldest entries are dropped if room fell below the margin.
  - The cache is dropped before anything that could need more memory than measured: a batch with more tokens or a
    longer sequence than any seen before the last safe point (caught by a forward pre-hook before any allocation),
    evaluation, generation and saving.
  - The cache is turned off for good after an OOM while admitting an entry.
  - An entry dies with its packed weight (weak reference) or on any in-place change to it (version counter).
  - It is used only by the LoRA kernels' own matmul sites, so the dense tensor never reaches other code.
- **Why it helps:** it removes up to 3 dequant passes per weight per micro-batch.
- **Expected gain:** for 1.7B the dense linear weights are about 2.8 GB of bf16, which fits next to a peak of about
  1.8 GB on 8 GB. The dequant is about 3.5 GB of traffic plus launches per pass, x 3 passes, so about 30 ms per
  1.2 s step: **about 3 to 4 %**. More on smaller batches, where the dequant share is larger.
- **Trade-off:** peak memory rises by the size of the cache (up to about 2.8 GB here). The owner's "peak memory"
  metric will regress unless this is opt-in, or shown separately as "cache memory that can be given back".
- **Status:** MISSING.
- **Numerics risk:** none (exact). Operational risk: OOM if the budget is wrong. Copy the conservative rules above.
- **Licence / source:** `unsloth/kernels/dequant_cache.py` (AGPL-3.0).

### 1.7 Skip the down projection in the checkpoint replay
- **What:** the replay only has to rebuild what the MLP backward saves: X and the gate and up outputs. The down GEMM
  output is never read, so it is skipped. This is only done when the decoder layer is the whole checkpointed
  function and nothing (hooks, overridden call, tracing) can observe the MLP output.
- **Status:** HAVE.
- **Licence / source:** `unsloth/kernels/fast_lora.py` (Apache-2.0).

### 1.8 Low-overhead eager Triton launches
- **What:** the first call for each specialisation goes through Triton's normal JIT path. Later calls launch the
  cached compiled kernel directly and skip Triton's per-call argument binding and heuristics wrappers. The cache key
  covers what Triton specialises on: dtypes, 16-byte pointer alignment, integers equal to 1, divisible by 16 or
  larger than int32, and the launch options. Profiler hooks keep the normal path. They also avoid calling
  Triton's ceiling-division helper (now a JIT function) on the host, and avoid heuristics wrappers on hot kernels such as RoPE.
- **Why it helps:** binding costs about the same as a small kernel (tens of microseconds). A QLoRA step launches
  thousands of small kernels: norms, RoPE, activations, dequant, LoRA pieces.
- **Expected gain:** about 3000 to 5000 launches per step x about 10 to 20 µs saved, so **about 1 to 4 %**,
  depending on how often the host is the bottleneck.
- **Status:** MISSING (most likely; check how the writer launches its Triton kernels).
- **Numerics risk:** none.
- **Licence / source:** `unsloth/kernels/triton_launch.py` (AGPL-3.0); `unsloth_zoo/triton_fast_launch.py` (AGPL-3.0).

---

## 2. Speed: per-op kernels

### 2.1 Fused per-head RMSNorm (QK-norm) and RoPE for Qwen3
- **What:** one forward launch and one backward launch handle Q and K together.
  - Grid = (rows = batch x seq) x (blocks of heads covering the Q heads, then the K heads). The head-block size is
    chosen from the head counts and head_dim. It uses 8 warps when block x head_dim is at least 4096, otherwise 4.
  - It reads the projection output in its natural [batch, seq, heads, head_dim] layout, so no transpose or
    contiguous copy is needed before RoPE.
  - It saves only the fp32 inverse RMS per (row, head), plus the inputs. The backward recomputes the normed value,
    applies the inverse rotation (sin negated), then the RMSNorm backward.
  - Outputs are always fresh tensors.
  - It falls back to separate norm and RoPE kernels when the norm weights are trainable, head_dim is odd, or the
    cos/sin tables are not a plain [positions, head_dim] table.
  - Rounding order matches the unfused pair: normed in the weight dtype, then rotated. The contraction is pinned to
    explicit FMA forms, so eager and compiled builds agree.
- **Why it helps:** it saves 2 to 4 launches per layer per pass, and one write and one read of Q and K.
- **Expected gain:** **about 1 to 2 %** for Qwen3. It does not apply to models without QK-norm.
- **Status:** MISSING. The writer has separate RMSNorm and RoPE kernels.
- **Numerics risk:** low. Keep the same rounding points as the unfused path and test bitwise against it.
- **Licence / source:** `unsloth/kernels/qk_norm_rope.py` (AGPL-3.0); call site `unsloth/models/qwen3.py` (Apache-2.0).

### 2.2 RoPE kernel layout tricks
- **What:** Q and K are rotated in one launch each way. Each program rotates a tile of several heads, instead of
  one program per (row, head) with half its lanes masked. Any strides are accepted (transposed views of the
  projections). It works in place when the input is contiguous, and writes a fresh tensor of the same layout
  otherwise. The backward is always out of place, because incoming grads may be shared or stride-0. Strides that
  depend on sequence length are runtime arguments, not compile-time constants, which avoids a recompile per length.
  The 64-bit row offset is widened only after the 32-bit div/mod. The cos/sin cache builds only the rows the batch
  can index, per device.
- **Status:** PARTIAL (check one launch for Q and K, multi-head tiles, and no transpose copies).
- **Licence / source:** `unsloth/kernels/rope_embedding.py` (LGPL-3.0).

### 2.3 RMSNorm details
- **Frozen weight:** the backward skips the dW reduction entirely when the norm weight is frozen (always, in LoRA).
- **Gradient reuse:** for pre-norm positions, whose output feeds only layers that return a fresh gradient, dX
  overwrites the incoming dY buffer instead of allocating.
- **Save the output instead of the input (opt-in):** the QKV and MLP steps already save the norm output Y, so the
  norm can save Y instead of X and recompute normed = Y / w in the backward. This saves one [tokens x hidden]
  activation per norm. It is not bitwise, and it is only used when |w| is clear of 0 and Y is not subnormal.
- **Narrow rows:** several rows per program for narrow rows (for example the 128-wide QK-norm), with a self-check
  that the reduction order is identical.
- **Warps:** a warps table per (capability, width) replaces the generic "next power of two" rule. An entry is
  kept only if it was at least 3 % faster on the geometric mean and never slower in any case.
- **Status:** PARTIAL (check the frozen-dW skip and the dY reuse; the rest is minor).
- **Licence / source:** `unsloth/kernels/rms_layernorm.py` (Apache-2.0).

### 2.4 SwiGLU backward in place
- **What:** the backward kernel overwrites its three inputs: the incoming grad buffer becomes h (needed for the
  down LoRA grads), and the gate and up output buffers become their own gradients. No new [tokens x intermediate]
  buffers are needed. The sigmoid is computed in fp32.
- **Status:** PARTIAL (the writer's forward is in place; check the backward).
- **Licence / source:** `unsloth/kernels/swiglu.py` (Apache-2.0).

### 2.5 What Unsloth does *not* fuse in training (room to do better)
- The residual add plus the next RMSNorm is fused only for decode. In training they stay separate ops.
- The base projections q/k/v and gate/up are not concatenated (see 1.2).
- The adapter grads are computed in the activation dtype (bf16), and autograd then casts them to the fp32 master.
  The writer's fp32 adapter grads are more accurate.

---

## 3. Speed and precision: the loss and the head

### 3.1 Fused head + cross-entropy that takes the gradient in the forward
- **What:** the loss op computes the loss and d(loss)/d(hidden) chunk by chunk in the forward. The backward only
  scales the stored gradient by the incoming scalar. Logits are never recomputed.
- **Frozen head on small cards (24.5 GB or less), the default for LoRA:** "flash-style" single sweep. For each block
  of rows, it walks the vocabulary in tiles, and for each tile:
  - GEMM the logits tile;
  - update the running max and the running sum of exp, online-softmax style;
  - turn the tile into probabilities in place;
  - accumulate the probability-weighted head rows into a [rows x hidden] accumulator, rescaled when the running max
    changes, exactly like the output accumulator of flash attention, with the head matrix playing both K and V.

  After the sweep: d(hidden) = (Σ p_j w_j - w_target) x grad scale. The target column's term is added exactly in
  fp32. No [rows x vocab] buffer exists, and only two GEMM-equivalents are paid (logits and p·W).
- **Why it helps:** compared with a fused CE that recomputes logits in the backward, it saves one full head GEMM,
  about 1.27 TFLOP per 2048 tokens here, or **about 5 to 6 %** of the step. Compared with Liger-style "gradient in
  forward", it also avoids the [chunk x vocab] logits buffer.
- **Status:** PARTIAL. The writer has a chunked fused linear + CE. Check whether the backward recomputes logits.
  If it does, this is the biggest single loss-side win.
- **Numerics risk:** moderate. Online rescaling must be done in fp32, and the accumulator kept in fp32.
- **Licence / source:** `unsloth_zoo/fused_losses/fused_linear.py` (AGPL-3.0); wrapper
  `unsloth_zoo/fused_losses/cross_entropy_loss.py`. Its header says AGPL-3.0, but some functions in it carry
  "licensed under LGPLv3" comments, so the licence is ambiguous.

### 3.2 Compact the labelled rows before the head
- **What:** a keep-mask is built from targets that are not the ignore index and lie inside the vocabulary. Only
  those rows are gathered (by index) and sent through the head and the loss. Ignored rows never touch the head
  GEMMs. The saved index has a fixed length (padded with zeros) and the kept count is held on the host, so the
  backward needs no nonzero and no device sync.
- **Why it helps:** with chat SFT and "train on responses only", 30 to 70 % of tokens are prompt or system tokens
  with label -100.
- **Expected gain:** the head is about 2.5 TFLOP of the about 21 TFLOP step. Skipping a masked fraction f saves
  about f x 12 % of the FLOPs, so **about 4 to 8 % for typical chat data**. Zero for raw-text pretraining-style
  data.
- **Status:** MISSING (most likely; check).
- **Numerics risk:** none.
- **Licence / source:** `unsloth_zoo/fused_losses/fused_linear.py` (AGPL-3.0).

### 3.3 Chunk sizing
- **Rows per chunk:** the largest power of two at or below tokens x hidden / vocab (the Liger rule). Rounding *up*
  doubles the transient.
- **Floor:** enough rows to keep the K = vocab GEMM busy. Fewer than about 512 rows starves it, so the floor is the
  power of two near 512 x 151936 / vocab, and at least 512.
- **Ceiling:** 4096 rows.
- **Memory cap:** half of the memory actually available. That is free plus reserved-but-unused, read once per device
  to avoid a host query each step. It is capped further, so that on huge cards one chunk never becomes the whole
  batch. Unchunkable allocations share this budget.
- **Vocab tiles:** 16384 columns wide. Every split bound and buffer stride is a multiple of 16, so Triton's
  "divisible by 16" specialisation is the same in every pass (otherwise passes disagree in the last bit). The head
  rows are padded to a multiple of 8 for cuBLAS.
- **Status:** PARTIAL (check the floor and ceiling and the free-memory cap).
- **Licence / source:** `unsloth_zoo/fused_losses/fused_linear.py` (AGPL-3.0).

### 3.4 Loss precision: the softmax-collapse fix and others
- **Softmax collapse:** in fp32, "lse - z_target" rounds to 0 once the margin passes about 16.6 nats, and the loss
  and gradient of confident tokens vanish. Unsloth computes the loss as softplus(log Σ_{j≠t} exp(z_j - m) + m - z_t),
  that is, from the log-sum of the *other* classes. This is exact past the cliff and never negative. log1p and expm1
  are built from plain exp and log with Kahan's trick.
- **Target column of the gradient:** p_t - 1 is taken as expm1(-loss), not exp(z_t - lse) - 1, which rounds to 0.
- **Logits in fp32:** bf16 inputs with an fp32 output from the GEMM itself (PyTorch's matmul with an fp32 output
  dtype, where cuBLAS supports it), rounded once. Without fp32 logits, the two largest logits of each 128-column
  group are restored to fp32 in the recompute. Groups are 128 wide, not 2048, because frequent tokens cluster at low
  ids. The forward and the recompute must use the same precision: an fp32 forward with a half-precision backward
  gave a gradient 3x worse.
- **No split-K:** the dz·W GEMM runs with PyTorch's reduced-precision-reduction switch off, so the split-K partial
  sums are not rounded to bf16, under a lock because the switch is process-wide.
- **Fully masked batch:** loss 0 and zero grads, not 0/0 = NaN. The divisor is clamped from 0 to 1 on the device.
- **Out-of-range label:** a device-side assert, not a host check, which would sync every step.
- **Status:** PARTIAL (check each item; the softmax-collapse form and fp32-output logits are the important ones).
- **Expected gain:** zero speed. It improves loss and gradient fidelity late in training, when the model is
  confident.
- **Licence / source:** `unsloth/kernels/cross_entropy_loss.py` (Apache-2.0); `unsloth_zoo/fused_losses/fused_linear.py`
  (AGPL-3.0).

### 3.5 Gradient-accumulation normalisation
- **What:** every micro-batch loss is sum / N. N is the number of counted targets over *all* micro-batches of the
  optimizer step, pre-fetched before the step starts. Targets are counted as shifted causal labels, plus the
  attention mask when the shapes match, and minus the first token of each later packed document. N is computed
  without a device sync, and all-reduced across ranks. A micro-batch with an empty shifted target contributes 0,
  and only an all-empty step is fatal.
- **Status:** PARTIAL (check: the global count over the step, packed-boundary exclusion, no host sync).
- **Licence / source:** `unsloth_zoo/loss_utils.py` (LGPL-3.0); `unsloth/models/_utils.py` (Apache-2.0).

---

## 4. Attention

### 4.1 Backend choice and dispatch overhead
- **Packed (padding-free) rows:** FlashAttention varlen. Without the external package, PyTorch's own flash kernel is
  called through a thin custom autograd step instead of PyTorch's varlen custom op. That op pays Python dispatch
  twice, an eligibility check and an RNG-state zeros launch per call, which costs more than the padding it saves on
  a step bound by launches.
- **GQA:** handled natively, without expanding K/V, unless that would force SDPA onto its math kernel.
- **Host-side lengths:** the packed sequence lengths are kept as a host tuple *before* the batch moves to the GPU,
  so max_seqlen and cu_seqlens need no device-to-host sync each step.
- **Status:** HAVE for the backend. PARTIAL for host lengths (check that no per-step read of a device tensor to the host happens).
- **Licence / source:** `unsloth/utils/attention_dispatch.py` (LGPL-3.0); `unsloth/utils/packing.py` (LGPL-3.0).

### 4.2 Keep the attention outputs through the checkpoint replay
- **What:** the first forward keeps each attention call's output, log-sum-exp and RNG state, on the GPU or in pinned
  host memory, and the replay of the same checkpointed call reuses them instead of running attention again. A
  replay that does not match, or a dropout call, is recomputed. In automatic mode it applies only to long training
  calls (query length 8192 or more on T4 and A100, 16384 or more on L4) and only while a device budget allows. The
  budget is learned from the allocator's running peak, and nothing is kept for a call larger than any already seen
  through a whole step.
- **Expected gain:** none at seq 1024, where attention is small. Large at 8k to 32k, where attention dominates the
  replay.
- **Status:** MISSING.
- **Licence / source:** `unsloth_zoo/saved_attention.py` (AGPL-3.0-or-later).

### 4.3 Per-length cuDNN plans
Unsloth pads Q/K/V to a sequence bucket so that cuDNN attention does not build a new plan per length. This matters
only where PyTorch picks cuDNN attention (H100, B200). It is not relevant on sm_86. Source:
`unsloth/utils/attention_dispatch.py` (LGPL-3.0).

---

## 5. Memory

### 5.1 Checkpoint policy
- **What:** a reentrant checkpoint per decoder layer, saving only the layer input. RNG state is *not* preserved
  (no dropout on the fast path), which saves the cost of capturing and restoring it on every layer. The embedding
  output is made to require grad, so the reentrant checkpoints give the adapters a gradient.
- **Status:** HAVE.
- **Licence / source:** `unsloth/models/llama.py` (Apache-2.0); `unsloth_zoo/gradient_checkpointing.py` (LGPL-3.0).

### 5.2 Offload policy details
- **Offload rules:**
  - Offload only activations larger than 2 MB.
  - Never offload the last checkpointed layer: its backward runs first, so the copy is pure cost. Its index is
    learned on the first pass.
  - Below seq 512, standard on-device checkpointing is faster (crossover about 384 to 512), so do not offload.
  - Unified-memory boards keep everything on the device.
- **Transfer mechanics:**
  - Copies run on a side stream through two GPU staging buffers (double buffering), each with its own "compute
    finished" event, so the next offload never overwrites a buffer still in use.
  - The host side is a persistent pool of pinned buffers, leased per checkpoint until its backward. Lowest free slot
    first.
  - Pinned buffers grow in steps of 1/8 of a power of two, so a buffer that grows with the sequence does not pin a
    fresh block each time (under 12.5 % slack). Large pinned blocks are allocated at their exact size, not rounded
    up to a power of two.
  - If pinning fails (WSL caps pinned memory at 1 to 2 GB), it falls back to pageable memory instead of crashing.
- **Optional prefetch:** during the backward of layer k, reload layer k-1 into the other staging buffer.
- **Dtype:** fp32 activations under bf16 autocast are stored as bf16. True fp32 runs store them exactly.
- **Status:** PARTIAL. The writer offloads on a side stream. Check: the last layer not offloaded, the size and
  sequence thresholds, the persistent pool, the double buffering with events, and the prefetch.
- **"Do better" note:** at seq 1024 x 2 the layer inputs total only about 28 x 8 MB = 230 MB. On 8 GB with a peak of
  about 1.8 GB, offloading buys nothing and costs PCIe traffic and host work. Neither Unsloth nor the writer seems to
  decide this from a budget on discrete GPUs: Unsloth always offloads above 2 MB there. A budget rule (5.3) such as
  "keep on device while it fits" is an easy **1 to 3 %**.
- **Licence / source:** `unsloth_zoo/gradient_checkpointing.py` (LGPL-3.0); `unsloth/models/_utils.py` (Apache-2.0).

### 5.3 Budget-driven use of idle VRAM (the general pattern)
- **What:** Unsloth sizes several optional "spend memory for speed" features from one rule, measured at safe points
  (after the optimizer step, activations freed):
  - room = free + reserved-unused - 2 x the largest transient seen - margin, where margin = max(1 GiB, 5 %);
  - honour any per-process memory fraction;
  - read the allocator peak, never reset it;
  - drop everything when a larger input than any measured arrives, before it allocates.

  It drives the dequant cache (1.6), the saved attention (4.2) and the CE chunk size (3.3).
- **Beyond Unsloth:** the same budget could decide *how many layers are not checkpointed at all*. For 1.7B at 2048
  tokens a full layer's saved activations are about 140 MB (my estimate), and 28 layers are about 3.9 GB. On 8 GB,
  checkpointing could be turned off for most layers, which removes most of the replay: about 1/3 of the linear
  FLOPs, so **up to about 20 to 25 %**, at the cost of peak memory. Unsloth does not do this on the LLM path.
  Present it to the owner as a "speed mode" with its memory cost shown.
- **Status:** MISSING.
- **Licence / source:** `unsloth/kernels/dequant_cache.py`, `unsloth_zoo/memory_budget.py`, `unsloth_zoo/saved_attention.py`
  (all AGPL-3.0).

### 5.4 Allocator settings
- **What:** expandable segments are set at import, unless the user set them, the platform is WSL or Windows, or a
  vLLM sleep mode needs them off. On older PyTorch they also set rounding to power-of-two divisions per size band
  (32 divisions up to 256 MB, 128 for 64 MB blocks, and so on). PyTorch 2.12 and later keep some allocator
  settings per thread, so Unsloth publishes them to every thread, including the autograd thread that runs the
  checkpoint replays.
- **Status:** PARTIAL (check expandable segments, and that settings apply on the autograd thread).
- **Licence / source:** `unsloth_zoo/__init__.py` (LGPL-3.0); `unsloth_zoo/torch_config.py` (AGPL-3.0).

### 5.5 Long-context memory
- **Tiled MLP:** the MLP is run in row tiles, each under a non-reentrant checkpoint, on a private copy of its rows,
  because the fused MLP backward writes dX into its input. This bounds the [tokens x intermediate] transients.
- **Sequence tiling:** the same idea for other modules that work token by token.
- **RoPE tables:** they grow to the needed length.
- **Status:** MISSING (only matters for long sequences; skip for seq 1024).
- **Licence / source:** `unsloth_zoo/tiled_mlp.py` (LGPL-3.0); `unsloth_zoo/sequence_tiling.py` (AGPL-3.0).

### 5.6 Embedding offload
- **What:** an *untied* input embedding that is frozen is moved to host RAM, and the lookup copies just the needed
  rows.
- **Status:** not applicable to Qwen3-1.7B, whose embeddings are tied, but useful for 8B-class models on 8 GB.
- **Licence / source:** `unsloth/models/_utils.py`, `unsloth/models/loader_utils.py` (Apache-2.0);
  `unsloth_zoo/offloaded_embedding.py` (AGPL-3.0).

### 5.7 Optimizer side
- **LoRA:** LoRA parameters are fp32 masters. The adapter step is tiny, so the optimizer is not the bottleneck.
- **Fast gradient bookkeeping:** zero-grad and grad-norm clipping walk a cached tuple of the parameters that have a
  gradient, instead of walking the module tree each step. The cache is invalidated when a module is registered or
  training starts. The result is bitwise identical.
- **Full fine-tuning (not this case):** a 12-bytes-per-parameter AdamW with a 16-bit error-correction term (an fp32
  master in effect); a fused AdamW with stochastic rounding back to bf16, seeded by (parameter index, step) so that
  resume and replicas agree; Q-GaLore.
- **Status:** PARTIAL (only the cached-parameter zero-grad and clip matter here; about 0.5 to 1 % on host time).
- **Licence / source:** `unsloth_zoo/fast_grad_params.py` (AGPL-3.0); `unsloth/optimizers/*` (AGPL or Apache).

---

## 6. Host overhead, compile and graphs

### 6.1 Per-decoder-block compile and CUDA graphs (padded batches only)
- **What:** one torch.compile region per decoder layer, with epilogue fusion and shape padding on and max-autotune
  *off*, because it multiplies first-step compile time per block. Per-block CUDA graphs are decided automatically.
  A probe phase measures host time against GPU time, and graphs are turned on only when the step is bound by
  launches and shapes are static. There is a cap of 2 distinct shapes (one fixed length plus a short last batch).
  Past the cap, graphs are turned off and the graph pool is released: 8 shapes cost 15 to 65 s and 3 to 4.75 GB.
  Packed or padding-free rows run uncompiled.
- **Padding cost model:** with padding-free not set, Unsloth simulates 256 batches drawn from the dataset's length
  distribution. It estimates padded GPU time at 50 % of the datasheet peak, and picks "padded + compiled" only when
  that estimate is below about 0.06 to 0.10 s per micro-batch (the step is bound by the host) on measured GPUs.
  Otherwise it picks padding-free. sm_86 is not in the table, so the 3070 gets padding-free.
- **Status:** MISSING. Low value for this GPU-bound 1.7B case. A "do better" option: round packed rows up to a
  fixed token bucket, so that packed steps also have static shapes and can be graphed.
- **Licence / source:** `unsloth/models/_block_compile.py` (AGPL-3.0); `unsloth/utils/padding_choice.py` (AGPL-3.0).

### 6.2 Python garbage-collector freeze
- **What:** the setup heap is frozen when the outermost training call starts, and again after the first step, so
  periodic GC passes do not rescan thousands of long-lived objects (model, tensors, closures). It is unfrozen on exit
  unless the caller had frozen it.
- **Expected gain:** it removes occasional stalls of several milliseconds. Small on average, but it smooths step
  time.
- **Status:** MISSING (most likely).
- **Licence / source:** `unsloth/models/_gc_train_scope.py` (AGPL-3.0).

### 6.3 No host syncs in the step
- **What:** they avoid any per-step host read. Counts and scales stay as device scalars, a fill kernel is used
  instead of building a device tensor from a Python number (a blocking copy), there is no scalar read-back to the host, the fp16 scale
  is read from attributes instead of a getter that syncs, and devices are queried once and cached.
- **Status:** PARTIAL (audit the writer's step with a CUDA trace for implicit syncs).
- **Licence / source:** spread over `unsloth_zoo/fused_losses/*`, `unsloth_zoo/loss_utils.py`, `unsloth/models/_utils.py`.

---

## 7. Numerics and stability

### 7.1 dtype policy
- **Compute and weights:** compute in bf16. Base weights are NF4 with double-quantised absmax, dequantised to bf16.
  LoRA A/B are fp32 masters, cast to bf16 on every call, and adapter grads come back as fp32 after the cast. Norm
  and embedding weights stay in their loaded dtype while frozen.
- **Trained norms:** a trained norm (full fine-tuning) is upcast to fp32. With bf16 masters about 60 % of Adam
  norm updates round to zero.
- **fp32 norm weights in a bf16 model:** these would turn the norm output into fp32 and break the next bf16
  linear, so the whole forward is wrapped in bf16 autocast.
- **fp16 GPUs:** the LoRA-first order is turned off, and fp16 trainable parameters get fp32 masters.
- **Status:** HAVE (the writer's fp32 adapter grads are better).
- **Licence / source:** `unsloth_zoo/training_utils.py` (LGPL-3.0); `unsloth/models/_utils.py` (Apache-2.0).

### 7.2 Tokenizer, template and data fixes
- **Untrained special tokens:** embedding and head rows for special tokens that were never trained (all zeros,
  tiny, or repeated vectors) are reset to the mean of the trained rows. This is only done when those tokens appear
  in the training data. The first and last 250 ids are checked.
- **Pad token:** if pad equals eos (the model then never learns to stop) or pad is missing, a reserved pad-like token
  already in the vocabulary is chosen. Any token with "pad" in its name is accepted. Otherwise the config's pad id
  is used, and only as a last resort is a new token added.
- **All labels masked:** detected up front and reported, because it gives a silent zero loss.
- **Packed documents:** the label at each document boundary is masked, so the last token of one document is never
  trained to predict the first token of the next.
- **Packing with responses-only masking:** default packing waits for a masker that works per document. A masker
  that reads a packed row as one conversation trains the next document's system prompt.
- **Status:** PARTIAL (check each item, especially the boundary label and pad equal to eos).
- **Licence / source:** `unsloth_zoo/tokenizer_utils.py` (LGPL-3.0); `unsloth_zoo/pad_token.py` (AGPL-3.0);
  `unsloth/trainer.py` (Apache-2.0); `unsloth_zoo/loss_utils.py` (LGPL-3.0).

### 7.3 Fallbacks and OOM behaviour (and how visible they are)
- **Triton NF4 compile failure:** library kernels are used for the rest of the run. OOM, tracing and compile errors
  are excluded. One notice.
- **Fused-loss Triton failure that is not an OOM:** two tries (to survive a race on the shared JIT cache), then a
  PyTorch path *on that device*.
- **Dequant cache OOM while admitting:** the cache is disabled for the process.
- **Pinned allocation failure:** pageable buffers instead (slower, no overlap).
- **Double-buffer staging OOM:** single buffer.
- **Per-arch kernel variants:** a self-check, then a fallback if the result differs.
- **No step-level OOM retry:** there is no automatic batch split or retry of a training step after an OOM.
- **No NaN or inf guard on the step:** it relies on the HF Trainer, which has none for bf16.
- **Visibility:** most fallbacks print once at most. Some are effectively silent, for example the per-device torch
  fallback of the fused loss and the cache shutdown.
- **"Do better":** count every fallback and show it in the run report. Add a cheap non-syncing finite check on the
  loss and grad norm: skip the step on NaN or inf, and log it.
- **Licence / source:** `unsloth/kernels/utils.py` (Apache-2.0); `unsloth_zoo/fused_losses/fused_linear.py`,
  `unsloth/kernels/dequant_cache.py` (AGPL-3.0); `unsloth_zoo/gradient_checkpointing.py` (LGPL-3.0).

### 7.4 Merge rounding for export
- **Stochastic rounding:** when LoRA is merged into 16-bit weights, round-to-nearest drops deltas below half a bf16
  unit of the weight. Unsloth rounds the merged weight stochastically (unbiased) with a seed per tensor, so the merge
  stays bit-reproducible.
- **Merge base:** by default it merges onto the original 16-bit checkpoint. For some architectures it merges onto
  dequant(W4) instead, because the adapter was trained against that.
- **Status:** MISSING (most likely).
- **Licence / source:** `unsloth_zoo/saving_utils.py` (LGPL-3.0).

---

## 8. Functionality on the text LoRA/QLoRA path (one or two lines each)

- **Packing:** on by default for text SFT, with no attention between documents and boundary labels masked. Turned
  off for stateful mixers (Mamba-like layers) and for some vision RoPE schemes.
- **Padding-free:** with padding-free not set, a cost model decides (6.1). sm_86 gets padding-free.
- **Token-balanced micro-batches (opt-in):** each step's rows are regrouped so micro-batches have near-equal
  supervised-token sums (largest differencing method). The normaliser is kept unchanged.
- **Long context:** RoPE tables extend on the fly, plus tiled MLP, sequence tiling, saved attention, and context
  parallel or Ulysses splits across GPUs.
- **LoRA init:** fast PiSSA-style and minor-component inits via a randomized SVD (Halko) and an fp32 shifted
  CholeskyQR without host syncs, falling back to Householder QR. rsLoRA and LoftQ are passed through.
- **Resume:** HF checkpoints. On preemption (a JIT checkpoint), all ranks vote over a CPU group to save at the same
  step.
- **Saving:** LoRA adapters, merged 16-bit weights, GGUF through llama.cpp conversion and quantisation, an Ollama
  template, and vLLM-compatible exports.
- **Pre-quantised loading:** pre-quantised 4-bit checkpoints, including "dynamic" ones that keep sensitive layers in
  16-bit, load faster and with less memory than quantising at load time.
- **Multi-GPU:** DDP, FSDP2 QLoRA (all-gathered 4-bit weights keep their quant state), tensor, pipeline and context
  parallel.

---

## 9. Weaknesses and bugs to avoid (or beat)

1. **Separate base GEMMs** for q/k/v and gate/up, each with its own dequant. The writer's concatenated GEMMs are
   already better. Keep them.
2. **Adapter grads in bf16** before the fp32 cast. The writer's fp32 grads are better.
3. **sm_86 untuned:** the CE chunk config, NF4 configs, padding model, saved-attention thresholds and norm warps are
   all defaults on this card. Tuning for sm_86 is an easy lead.
4. **Packed runs are uncompiled and ungraphed** because the total length changes every step. Bucket the total
   token count to fix this.
5. **The offload policy ignores the budget** on discrete GPUs: it always offloads inputs above 2 MB, even when VRAM
   is mostly idle.
6. **No NaN step guard and no step-level OOM retry.** Some fallbacks are quiet (7.3).
7. **Over 100 environment switches**, and a per-feature special case for many torch and Inductor versions: many
   comments record miscompiles, for example wrong LoRA gradients from traced backwards before torch 2.11, and
   in-place ops on returned tensors that zero compiled grads. Lesson: keep the training kernels as opaque custom
   ops, or run them eagerly. Do not let Inductor trace through a hand-written autograd step unless the PyTorch
   version is pinned and tested.
8. **Licence headers are mixed** (Apache, LGPL, AGPL), and at least one zoo file has an AGPL header with LGPL
   comments inside. That matters for any reuse audit.
9. **Determinism details they had to fix** and the writer should copy as rules:
   - pin FMA contraction in the kernels, so eager and compiled builds agree;
   - keep every Triton buffer stride divisible by 16, so specialisation is the same in all passes;
   - never zero-fill a buffer that an addmm with beta 0 will overwrite;
   - avoid symbolic shapes of 0 or 1 in compiled code (they specialise and recompile).

---

## 10. Ranked list for Qwen3-1.7B QLoRA r16 on 8 GB (MISSING / PARTIAL only)

Gains are my estimates from the step budget in section 0, not measurements. Measure before and after, as the
owner's rules require.

| Rank | Technique | Status | Est. speed gain | Memory effect | Numerics risk |
|---|---|---|---|---|---|
| 1 | CE gradient in the forward, single flash-style sweep over vocab tiles, no logits recompute (3.1) | PARTIAL, verify | 5-6 % if the writer recomputes logits now, else 0 | slightly lower | moderate (fp32 online rescale) |
| 2 | Compact labelled rows before the head (3.2) | MISSING | 4-8 % on chat SFT with masked prompts, 0 on raw text | lower | none |
| 3 | VRAM-budgeted dequant cache (1.6), driven by the budget rule (5.3) | MISSING | 3-4 % | peak up to +2.8 GB (opt-in or reported separately) | none (exact) |
| 4 | LoRA-first accumulation in the GEMM epilogue, forward and dX (1.1) | PARTIAL, verify order | 3-5 % | neutral | low (bf16/fp32 only) |
| 5 | Budget-aware offload: keep on device when it fits, never offload the last layer, thresholds, persistent pinned pool, double buffer, prefetch (5.2) | PARTIAL | 1-3 % | +about 230 MB at this config when kept | none |
| 6 | Low-overhead Triton launches, GC freeze, no host syncs (1.8, 6.2, 6.3) | MISSING / PARTIAL | 1-4 % | none | none |
| 7 | Single-launch bit-exact NF4 dequant kernel with per-arch configs (1.4) | MISSING | 1-2 % (less with the cache) | none | none if bit-exact |
| 8 | Fused QK-norm + RoPE for Qwen3 (2.1) | MISSING | 1-2 % | slightly lower | low |
| 9 | Shared adapter GEMMs: one X·[A...] and a grouped LoRA backward (1.2) | PARTIAL | 1-2 % | slightly lower | none |
| 10 | dX into the saved-input buffer, SwiGLU backward in place, RMSNorm frozen-dW skip and dY reuse (1.3, 2.3, 2.4) | PARTIAL | under 1 % | lower peak (one [T x H] or [T x I] per block) | low |
| 11 | Loss precision: softmax-collapse-safe CE, fp32-output logits, no split-K, empty-batch and label guards (3.4) | PARTIAL | 0 | none | improves numerics |
| 12 | GA normaliser over the whole step, packed-boundary exclusion, no sync (3.5) and data fixes (7.2) | PARTIAL | 0 | none | correctness |
| 13 | Chunk sizing rules for the fused CE (3.3) and allocator settings on every thread (5.4) | PARTIAL | under 1 % | smoother peak | none |
| 14 | NaN/inf step guard, fallback counters in the run report (7.3), "do better" | MISSING | 0 | none | stability |
| 15 | Stochastic-rounding merge for export (7.4) | MISSING | 0 | none | better export fidelity |
| 16 | Block compile and CUDA graphs with bucketed packed shapes (6.1) | MISSING | low here (GPU-bound) | graph pool | low |
| 17 | Saved attention through the replay (4.2), tiled MLP (5.5) | MISSING | 0 at seq 1024; large at 8k or more | budgeted | none |

**Beyond Unsloth (largest single lever on 8 GB):** use the budget rule of 5.3 to leave some or most layers
un-checkpointed when VRAM is idle. For 1.7B at 2048 tokens this removes most of the replay pass, for **up to about
20 to 25 %**, at a measured and displayed memory cost. Unsloth does not do this for text LLMs.
