# FEAT-16: more QLoRA variants; FP8 training and NVFP4 export blocked (2026-12-01)

## What is done
- New training option `quantization` (hyperparams.py `QUANTIZATIONS`): `nf4_dq`, `nf4`, `fp4_dq`, `fp4`, `int8`.
  `nf4_dq` is the plan's own QLoRA base, NF4 with double quantisation. `nf4` and `fp4` are 4-bit without double
  quantisation. `fp4_dq` is FP4 with double quantisation. `int8` is the bitsandbytes 8-bit base (LLM.int8,
  `load_in_8bit`).
- When the option is absent, nothing changes. The plan still prefers a 16-bit LoRA when it fits and falls back to
  `nf4_dq`, and the `BitsAndBytesConfig` keywords are byte for byte the ones of before (unit test).
- When the option is given, the plan trains that quantised base only. `lora_memory.BASE_BYTES` sizes the base with
  its own bytes per weight: 0.55 B for the double-quantised 4-bit bases, 0.6 B for the others and 1.1 B for int8.
  When the base does not fit, the plan refuses it and names it.
- Text worker: `lora_worker.quantization_options(hyper, dtype)` builds the `BitsAndBytesConfig` keywords.
- Vision worker: `lora_vision.vision_quantization` builds the same keywords. It adds `llm_int8_skip_modules`, so
  the vision tower and the projector stay unquantised for 4-bit and 8-bit bases alike.
- Refusals, with the reason the plan gives for each:
  - unsloth backend with any base other than `nf4_dq`: Unsloth loads its own NF4 base;
  - no bitsandbytes in the training Python;
  - int8 on anything other than CUDA or ROCm;
  - LoftQ with an FP4 or int8 base: peft's LoftQ only reads NF4;
  - the option together with full fine-tuning;
  - a CPU run;
  - a GPU without bitsandbytes' quantised layers.
- LoftQ becomes usable on an 8 GB GPU where a 16-bit LoRA fits: asking for `nf4_dq` makes it a QLoRA run.
- The run record (`hyperparams.resolved`) names the base each QLoRA run trained on.
- carlegid_triton backend: `carlegid_kernels/nf4.py` already decodes NF4 and FP4, nested or not, through
  `quant_state.code`. Its patches only take `Linear4bit` layers, so an int8 base trains on peft's own path.
  `nf4.py` was not changed.
- UI: a "Quantised base (QLoRA)" field in the training form's advanced options, with labelled choices. Its seven
  strings are translated in all 10 languages (`extract_i18n.py --check`: 0 missing).
- Bench: `scripts/training/lora_quant_bench.py`. Each variant trains in a fresh `lora_bench_child.py` process
  with the worker's own loader. All variants use the same token batches, seed, rank and backend.
- For each variant the bench records:
  - the median step time and tokens/s;
  - torch's peak allocated memory and nvidia-smi's per-process peak;
  - every step's loss, and the gap to the `nf4_dq` reference.
- Before each variant the bench waits until no chat is in progress, ComfyUI is idle and the GPU is cool. A chat
  that starts during a variant stops that variant at once (it yields), and the variant runs again once the chat
  is over.

## Tests
- `tests/unit/domains/science/mlresearch/training/test_lora_quantization.py`: 27 tests. They cover:
  - the `BitsAndBytesConfig` keywords of every variant, and the default being unchanged;
  - the vision skip list;
  - validation, compatibility and the run record;
  - the plan with and without the option, per-base memory sizing and the refusals;
  - LoftQ with an asked-for base.
- The training unit tests (`tests/unit/domains/science/mlresearch/training/`), `tests/test_structure.py`,
  `ruff check engine tests scripts`, `extract_i18n.py --check` and `dependency_map.py --check` all pass.
- Two subprocess tests failed while many agents loaded the machine and passed when rerun alone:
  - `test_image_kind::test_the_real_worker_trains_an_image_adapter` (alone: passed in 123 s);
  - `test_lora_cpt::test_cpt_on_a_tiny_model_in_the_training_python` (alone: passed in 17 s).
  Neither touches the changed files.

## GPU measurement (not run yet: queued)
The smoke needs the shared GPU lock. While this work was done, more than ten other runs were queued on that lock,
so the measurement is handed to the coordinator's GPU queue with this exact command (dry run checked: it prints
the five child commands and stops). The token batches are already prepared in
`scratchpad/feat16/quant_bench_work/batches_1024x2.json`.

    flock <scratchpad>/gpu.lock bash <scratchpad>/feat16/gpu_run.sh <worktree> <scratchpad>

The script checks `/api/chat-active/all` and releases CarlEgid's idle models (`/api/system/release`, as
`lora_backend_bench.py --release` does). It then runs, under `timeout 1680`:

    ~/miniforge3/bin/python scripts/training/lora_quant_bench.py --model <scratchpad>/qwen3-1.7b \
      --out <scratchpad>/feat16/rows.json --work <scratchpad>/feat16/quant_bench_work --cool-c 65 --timeout 300 --retries 1

Run settings: Qwen3-1.7B, carlegid_triton backend, rank 16, 1,024 tokens x batch 2, seed 42, 3 warm-up steps and 20
measured steps per variant. The variants are `nf4_dq` (the reference), `nf4`, `fp4_dq`, `fp4` and `int8`.
Estimate: about 10 to 15 minutes, plus the cooling waits.

Decision rule: no default changes. A variant can become a plan choice only when it shows a measured gain over
`nf4_dq` (less VRAM, or faster steps at no more VRAM) with a loss tail within the run-to-run noise. Until it is
measured, every variant stays opt-in, and the plan's own choice is still 16-bit when it fits, else `nf4_dq`.

## Still open, and why
- **FP8 training.** Blocked by the hardware. The RTX 3070 Laptop is sm_86 (nvidia-smi compute_cap 8.6) and has no
  FP8 tensor cores, which need sm_89 or later (Ada, Hopper, Blackwell). None of transformer_engine, torchao or
  modelopt is installed in `~/miniforge3`. The owner's Windows PC has an NVIDIA GPU of unknown model, so it may
  be able to run FP8. Installing anything needs the owner's OK.
- **NVFP4 export.** Blocked by missing packages and hardware. It needs modelopt or llm-compressor /
  compressed_tensors, and none is installed. Using an NVFP4 model also needs a Blackwell GPU (sm_100 / sm_120).
  (Update: built since G:001.0625 with CarlEgid's own writer, `scripts/training/nvfp4_export.py`.)

## 2026-12-07: compute precision, PiSSA and OLoRA
What the training Python (`~/miniforge3/bin/python`) has, read without installing anything: torch 2.11.0,
bitsandbytes 0.50.2, peft 0.21.2, transformers 5.15.0, accelerate 1.15.0; no transformer_engine, no torchao.
Already there before this step: NF4 / FP4, double quantisation on or off, the 8-bit base and LoftQ (above).

- New option `compute_dtype`: `bf16` or `fp16`. Absent, the plan keeps its own choice (bf16 when the GPU has it,
  else fp16). `bf16` on a GPU without bf16 is refused, and so is the option on a CPU run (fp32). Both use 2 bytes a
  value, so the memory estimate does not change. fp16 trains with the Trainer's loss scaler.
- **FP8 is answered, not offered.** Asking `compute_dtype` `fp8` (or `float8...`) gets the reason: FP8 tensor
  cores need compute capability 8.9 or later, and no FP8 training library is installed. The Training page's label
  says it too. This GPU (RTX 3070 Laptop) is compute capability 8.6.
- New option `lora_init`: `pissa` or `olora`, peft's `init_lora_weights` (peft >= 0.11).
  - PiSSA puts the top singular vectors of each adapted weight into the adapter. OLoRA uses its QR factors. Both
    train on the residual of the base.
  - PiSSA needs a 16-bit base: peft refuses a quantised one. So the plan refuses PiSSA when only QLoRA fits, or when
    a quantised base is asked for. OLoRA also works on a 4-bit or 8-bit base: peft dequantises, factors and
    quantises the residual again.
  - Refused with unsloth, with LoftQ (two initialisations), with DoRA (the adapter could not be converted back), with
    full fine-tuning, and on Apple MPS (no SVD / QR there).
  - The plan adds the initialisation's peak (the base, the adapter, and the widest adapted weight about four times
    in fp32) to its VRAM estimate, and refuses the run when that does not fit.
- The adapter before the first step is saved in `<run>/adapter_init`. A resume initialises again the same way, and
  then the checkpoint's weights load over it. This was checked through peft: the same logits.
- The saved adapter is converted for the original base: `W + s (B A - B0 A0)` written as a plain LoRA of rank 2r.
  The scaling stays the same (alpha x 2, or x sqrt 2 with rank-stabilised LoRA). So the export, the merge and the
  bf16 evaluation read an ordinary adapter.
  - The conversion is CarlEgid's own (`scripts/training/lora_variants.py`). It works on the safetensors bytes with
    numpy only, so it also runs in the engine's Python, which has neither peft nor safetensors.
  - Exporting a checkpoint of such a run converts it first, into `<run>/export/<checkpoint>/adapter`. The checkpoint
    folder itself is never written.
- Defaults are unchanged. Without the two options, the plan, the `LoraConfig` keywords and the saved adapter are
  the ones of before (unit tests).
- Tests: `tests/unit/domains/science/mlresearch/training/test_lora_variants.py` (25). It includes a tiny random Llama
  on the CPU in a training Python, through peft itself:
  - PiSSA, OLoRA, and PiSSA with rank-stabilised LoRA leave the model unchanged at the start;
  - the original base plus the converted adapter gives the trained model's logits, and so does an exported
    checkpoint and a resumed run (difference below 1e-4).

GPU check, queued: OLoRA on the NF4 and int8 bases, PiSSA on the 16-bit base, and fp16 compute on carlegid_triton.
Each needs a real run on the GPU. Until it is measured, all of them stay opt-in.
