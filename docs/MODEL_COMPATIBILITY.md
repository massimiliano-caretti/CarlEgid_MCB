# Model compatibility

Generated from the code by `python scripts/training/compat_matrix.py`; never edit it by hand (tests/tooling/test_compat_matrix.py fails when it is not current). **measured** = measured on the owner's machine and recorded in docs/research/2026-11-25-finetuning-backends-measured.md; `code` = supported by the code (and its unit tests), not measured here. A fallback is what runs instead when an optimisation does not apply.

## Model families

The family is the one CarlEgid detects for a model (engine/llm/catalogue/model_families.py: its name, else its chat template, else its architecture). The models are those of the model guide (engine/llm/catalogue/model_catalogue.py CATALOGUE); their contexts are the guide's native contexts, rounded (`ollama show` gives the exact one of an installed model). Audio lists the speech engines (engine/assistant/artifacts/runtime/speech_voices.py, engine/assistant/speech/clone_engines.py).

### gpt-oss

Native tool-call markers checked in the template: `to=functions`, `<|call|>`; text formats recovered: `harmony`.

| Modality | Models (guide / engines) | Max context | Inference | Fine-tuning | Status |
| --- | --- | --- | --- | --- | --- |
| text | gpt-oss:20b | 131,072 | Ollama; llama-server (GGUF, opt-in per model); MLX folders (macOS Apple silicon only, model_folders.mlx: off); OpenAI-compatible endpoints (remote_models.enabled: off, the chat leaves this computer) | LoRA; QLoRA where bitsandbytes has a 4-bit backend; chunked loss unless the config transforms the logits; carlegid_triton: no kernel patched (only model types `llama`, `qwen2`, `qwen3`, `mistral`), its PyTorch path | code |
| vision | none in the guide | - | Ollama (vision models); llama-server with the model's mmproj (llamacpp.vision: on); a remote endpoint declared with vision | LoRA / QLoRA on the language model, image-text examples (FEAT-10, lora_vision.py) | - |
| audio | none in the guide | - | - | - | - |
| embedding | none in the guide | - | Ollama | embedding run (contrastive; full or LoRA) on a local sentence-transformers folder or encoder | code |

### deepseek

Native tool-call markers checked in the template: `tool▁call`, `tool_call`; text formats recovered: `deepseek_tags`, `json_parameters`.

| Modality | Models (guide / engines) | Max context | Inference | Fine-tuning | Status |
| --- | --- | --- | --- | --- | --- |
| text | none in the guide | - | Ollama; llama-server (GGUF, opt-in per model); MLX folders (macOS Apple silicon only, model_folders.mlx: off); OpenAI-compatible endpoints (remote_models.enabled: off, the chat leaves this computer) | LoRA; QLoRA where bitsandbytes has a 4-bit backend; chunked loss unless the config transforms the logits; carlegid_triton: no kernel patched (only model types `llama`, `qwen2`, `qwen3`, `mistral`), its PyTorch path | code |
| vision | none in the guide | - | Ollama (vision models); llama-server with the model's mmproj (llamacpp.vision: on); a remote endpoint declared with vision | LoRA / QLoRA on the language model, image-text examples (FEAT-10, lora_vision.py) | - |
| audio | none in the guide | - | - | - | - |
| embedding | none in the guide | - | Ollama | embedding run (contrastive; full or LoRA) on a local sentence-transformers folder or encoder | code |

### mistral

Native tool-call markers checked in the template: `[TOOL_CALLS]`; text formats recovered: `mistral_tool_calls`, `json_parameters`.

| Modality | Models (guide / engines) | Max context | Inference | Fine-tuning | Status |
| --- | --- | --- | --- | --- | --- |
| text | devstral:24b | 131,072 | Ollama; llama-server (GGUF, opt-in per model); MLX folders (macOS Apple silicon only, model_folders.mlx: off); OpenAI-compatible endpoints (remote_models.enabled: off, the chat leaves this computer) | LoRA; QLoRA where bitsandbytes has a 4-bit backend; chunked loss unless the config transforms the logits; carlegid_triton kernels on model types `mistral` | code |
| vision | none in the guide | - | Ollama (vision models); llama-server with the model's mmproj (llamacpp.vision: on); a remote endpoint declared with vision | LoRA / QLoRA on the language model, image-text examples (FEAT-10, lora_vision.py) | - |
| audio | none in the guide | - | - | - | - |
| embedding | none in the guide | - | Ollama | embedding run (contrastive; full or LoRA) on a local sentence-transformers folder or encoder | code |

### phi

Native tool-call markers checked in the template: `<|tool_call|>`, `functools`, `<|tool|>`; text formats recovered: `functools`, `json_parameters`.

| Modality | Models (guide / engines) | Max context | Inference | Fine-tuning | Status |
| --- | --- | --- | --- | --- | --- |
| text | none in the guide | - | Ollama; llama-server (GGUF, opt-in per model); MLX folders (macOS Apple silicon only, model_folders.mlx: off); OpenAI-compatible endpoints (remote_models.enabled: off, the chat leaves this computer) | LoRA; QLoRA where bitsandbytes has a 4-bit backend; chunked loss unless the config transforms the logits; carlegid_triton: no kernel patched (only model types `llama`, `qwen2`, `qwen3`, `mistral`), its PyTorch path | code |
| vision | none in the guide | - | Ollama (vision models); llama-server with the model's mmproj (llamacpp.vision: on); a remote endpoint declared with vision | LoRA / QLoRA on the language model, image-text examples (FEAT-10, lora_vision.py) | - |
| audio | none in the guide | - | - | - | - |
| embedding | none in the guide | - | Ollama | embedding run (contrastive; full or LoRA) on a local sentence-transformers folder or encoder | code |

### gemma

Native tool-call markers checked in the template: `tool_call`, `tool_code`, `<start_function_call>`; text formats recovered: `tool_code`, `json_parameters`.

| Modality | Models (guide / engines) | Max context | Inference | Fine-tuning | Status |
| --- | --- | --- | --- | --- | --- |
| text | gemma3:4b, gemma3:12b | 131,072 | Ollama; llama-server (GGUF, opt-in per model); MLX folders (macOS Apple silicon only, model_folders.mlx: off); OpenAI-compatible endpoints (remote_models.enabled: off, the chat leaves this computer) | LoRA; QLoRA where bitsandbytes has a 4-bit backend; chunked loss unless the config transforms the logits; carlegid_triton: no kernel patched (only model types `llama`, `qwen2`, `qwen3`, `mistral`), its PyTorch path | code |
| vision | gemma3:4b, gemma3:12b | 131,072 | Ollama (vision models); llama-server with the model's mmproj (llamacpp.vision: on); a remote endpoint declared with vision | LoRA / QLoRA on the language model, image-text examples (FEAT-10, lora_vision.py) | code |
| audio | none in the guide | - | - | - | - |
| embedding | none in the guide | - | Ollama | embedding run (contrastive; full or LoRA) on a local sentence-transformers folder or encoder; the Ollama GGUF cannot be trained, its weights: embeddinggemma -> google/embeddinggemma-300m | code |

### qwen

Native tool-call markers checked in the template: `<tool_call>`; text formats recovered: none.

| Modality | Models (guide / engines) | Max context | Inference | Fine-tuning | Status |
| --- | --- | --- | --- | --- | --- |
| text | qwen3.5:4b, qwen3:8b, qwen3:4b, qwen3:1.7b, qwen3-coder:30b, qwen2.5-coder:14b, qwen2.5-coder:7b, qwen2.5-coder:1.5b, qwen3-vl:8b, qwen2.5vl:7b, qwen2.5vl:3b | 262,144 | Ollama; llama-server (GGUF, opt-in per model); MLX folders (macOS Apple silicon only, model_folders.mlx: off); OpenAI-compatible endpoints (remote_models.enabled: off, the chat leaves this computer) | LoRA; QLoRA where bitsandbytes has a 4-bit backend; chunked loss unless the config transforms the logits; carlegid_triton kernels on model types `qwen2`, `qwen3` | **measured**: QLoRA of Qwen3-1.7B on NVIDIA GeForce RTX 3070 Laptop GPU, backends `peft`, `carlegid`, `liger`, `unsloth`, `carlegid_triton`; everything else code |
| vision | qwen3.5:4b, qwen3-vl:8b, qwen2.5vl:7b, qwen2.5vl:3b | 262,144 | Ollama (vision models); llama-server with the model's mmproj (llamacpp.vision: on); a remote endpoint declared with vision | LoRA / QLoRA on the language model, image-text examples (FEAT-10, lora_vision.py) | code |
| audio | qwen3tts | - | qwen3tts (voice clone engine) | qwen3tts: not trainable (the qwen_tts package is inference only (its repository's fine-tuning scripts are not installed)) | code |
| embedding | qwen3-embedding:0.6b | 32,768 | Ollama | embedding run (contrastive; full or LoRA) on a local sentence-transformers folder or encoder; the Ollama GGUF cannot be trained, its weights: qwen3-embedding -> Qwen/Qwen3-Embedding-0.6B | code |

### llama

Native tool-call markers checked in the template: `<|python_tag|>`, `"parameters"`, `ipython`; text formats recovered: `python_tag`, `json_parameters`.

| Modality | Models (guide / engines) | Max context | Inference | Fine-tuning | Status |
| --- | --- | --- | --- | --- | --- |
| text | llama3.2:3b, llama3.2-vision:11b | 131,072 | Ollama; llama-server (GGUF, opt-in per model); MLX folders (macOS Apple silicon only, model_folders.mlx: off); OpenAI-compatible endpoints (remote_models.enabled: off, the chat leaves this computer) | LoRA; QLoRA where bitsandbytes has a 4-bit backend; chunked loss unless the config transforms the logits; carlegid_triton kernels on model types `llama` | code |
| vision | llama3.2-vision:11b | 131,072 | Ollama (vision models); llama-server with the model's mmproj (llamacpp.vision: on); a remote endpoint declared with vision | LoRA / QLoRA on the language model, image-text examples (FEAT-10, lora_vision.py) | code |
| audio | none in the guide | - | - | - | - |
| embedding | none in the guide | - | Ollama | embedding run (contrastive; full or LoRA) on a local sentence-transformers folder or encoder | code |

### other families (generic profile)

Native tool-call markers checked in the template: none; text formats recovered: none.

| Modality | Models (guide / engines) | Max context | Inference | Fine-tuning | Status |
| --- | --- | --- | --- | --- | --- |
| text | none in the guide | - | Ollama; llama-server (GGUF, opt-in per model); MLX folders (macOS Apple silicon only, model_folders.mlx: off); OpenAI-compatible endpoints (remote_models.enabled: off, the chat leaves this computer) | LoRA; QLoRA where bitsandbytes has a 4-bit backend; chunked loss unless the config transforms the logits; carlegid_triton: no kernel patched (only model types `llama`, `qwen2`, `qwen3`, `mistral`), its PyTorch path | code |
| vision | none in the guide | - | Ollama (vision models); llama-server with the model's mmproj (llamacpp.vision: on); a remote endpoint declared with vision | LoRA / QLoRA on the language model, image-text examples (FEAT-10, lora_vision.py) | - |
| audio | piper, kokoro, chatterbox, whisperspeech, whisperspeech_medium | - | piper (CarlEgid voice); kokoro (CarlEgid voice); chatterbox (voice clone engine); whisperspeech (voice clone engine); whisperspeech_medium (voice clone engine) | piper: fine-tune from a checkpoint (rhasspy/piper-checkpoints); kokoro: not trainable (Kokoro's training code is not published); chatterbox: not trainable (chatterbox-tts is inference only); whisperspeech: no fine-tuning path in the code; whisperspeech_medium: no fine-tuning path in the code | code |
| embedding | bge-m3, nomic-embed-text | 8,192 | Ollama | embedding run (contrastive; full or LoRA) on a local sentence-transformers folder or encoder; the Ollama GGUF cannot be trained, its weights: bge-m3 -> BAAI/bge-m3, nomic-embed-text -> nomic-ai/nomic-embed-text-v1.5, mxbai-embed-large -> mixedbread-ai/mxbai-embed-large-v1, all-minilm -> sentence-transformers/all-MiniLM-L6-v2, snowflake-arctic-embed -> Snowflake/snowflake-arctic-embed-l, granite-embedding -> ibm-granite/granite-embedding-278m-multilingual | code |

## Accelerators

Inference: CarlEgid's llama-server picks the build that suits the GPU found (engine/llm/backends/llamacpp/accelerators.py, builds.py; llamacpp.accelerator forces one); Ollama detects its own. Fine-tuning: the training Python's torch backend (scripts/training/lora_hardware.py); 4-bit QLoRA where bitsandbytes has a backend (lora_hardware.bitsandbytes_4bit).

| Accelerator | llama-server builds (best first) | Training torch backend | QLoRA (4-bit) | Fine-tuning status |
| --- | --- | --- | --- | --- |
| NVIDIA (CUDA) | cuda > vulkan | cuda | yes (compute capability >= 6.0; no at 5.2) | **measured** |
| AMD (ROCm) | rocm > vulkan | hip | yes | code |
| Intel (XPU) | sycl > vulkan | xpu | yes | code |
| Apple (MPS) | metal | mps | Apple silicon only (Intel Mac: no) | code |
| CPU only | cpu | cpu | no: LoRA in 16 bits only (a CPU run needs --allow-cpu, models up to 1.5 B parameters) | code |

### Fine-tuning backends by accelerator

What `lora_backends.choose` answers with every optional package installed (torch 2.9.0, transformers 4.53.0, peft 0.17.0, accelerate 1.0.0, bitsandbytes 0.45.0, liger_kernel 0.6.0, unsloth 2025.1, unsloth_zoo 2025.1, triton 3.3.0); a backend whose packages are missing is refused, never substituted. **measured** marks the backends of the research record on its accelerator.

| Backend | NVIDIA (CUDA) | AMD (ROCm) | Intel (XPU) | Apple (MPS) | CPU only |
| --- | --- | --- | --- | --- | --- |
| `auto` | carlegid: auto: no measured comparison of the backends on this machine yet, CarlEgid's own path | carlegid: auto: no measured comparison of the backends on this machine yet, CarlEgid's own path | carlegid: auto: no measured comparison of the backends on this machine yet, CarlEgid's own path | carlegid: auto: no measured comparison of the backends on this machine yet, CarlEgid's own path | carlegid: auto: no measured comparison of the backends on this machine yet, CarlEgid's own path |
| `carlegid` | **measured**; runs | runs | runs | runs | runs |
| `peft` | **measured**; runs | runs | runs | runs | runs |
| `liger` | **measured**; runs | runs | refused: the liger backend needs Triton on an NVIDIA (CUDA) or AMD (ROCm) GPU | refused: the liger backend needs Triton on an NVIDIA (CUDA) or AMD (ROCm) GPU | refused: the liger backend needs Triton on an NVIDIA (CUDA) or AMD (ROCm) GPU |
| `unsloth` | **measured**; runs | refused: the unsloth backend is supported here only on an NVIDIA (CUDA) GPU | refused: the unsloth backend is supported here only on an NVIDIA (CUDA) GPU | refused: the unsloth backend is supported here only on an NVIDIA (CUDA) GPU | refused: the unsloth backend is supported here only on an NVIDIA (CUDA) GPU |
| `carlegid_triton` | **measured**; runs | runs | runs (carlegid_triton without Triton on a CUDA / ROCm GPU: the PyTorch fallback of each kernel) | runs (carlegid_triton without Triton on a CUDA / ROCm GPU: the PyTorch fallback of each kernel) | runs (carlegid_triton without Triton on a CUDA / ROCm GPU: the PyTorch fallback of each kernel) |

Packages missing (NVIDIA):

- `liger`: liger-kernel is not installed in <training python>; the plan names: `<training python> -m pip install liger-kernel   # BSD-2-Clause`
- `unsloth`: unsloth + unsloth_zoo not installed in <training python>; the plan names: `conda create -n carlegid_unsloth python=3.11 -y`; `conda run -n carlegid_unsloth python -m pip install unsloth unsloth_zoo`; `then pass --python ~/miniforge3/envs/carlegid_unsloth/bin/python (or set steering.python)`
- licences: liger_kernel BSD-2-Clause, unsloth Apache-2.0, unsloth_zoo LGPL-3.0

## Optimisations and their fallbacks

From scripts/training/lora_backends.py (the fallback texts are the notes it writes into the plan). On by default only when the numerics are unchanged.

| Optimisation | Setting (default) | Applies with | Fallback, and why | Status |
| --- | --- | --- | --- | --- |
| chunked loss | training_chunked_loss: on | `carlegid`, `carlegid_triton` | the plain HF loss (full logits) when the config sets one of `final_logit_softcapping`, `logit_scale`, `logits_scaling`, `output_multiplier_scale` or the head is not a plain linear layer (lora_loss.supports_chunked_loss, checked at load); peft keeps the full logits, liger and unsloth use their own fused loss | **measured** (NVIDIA GeForce RTX 3070 Laptop GPU, Qwen3-1.7B) |
| padding-free packing | training_packing: off | `carlegid`, `carlegid_triton`, transformers >= 4.53 | packing off: transformers 4.52.0 has no boundary-aware packed attention (needs >= 4.53); padded batches grouped by length instead | code |
| selective recomputation | training_recompute: auto | `carlegid`, `carlegid_triton` | every layer recomputed (`all`) on the other backends, and from an out-of-memory error on | **measured** |
| 8-bit / paged optimizer | training_optimizer: default | all but peft, NVIDIA + bitsandbytes | optimizer 8bit needs bitsandbytes on an NVIDIA GPU: the default optimizer is used | code |
| expandable allocator | training_allocator: on | all but peft, NVIDIA only | `PYTORCH_ALLOC_CONF` from torch 2.9, `PYTORCH_CUDA_ALLOC_CONF` before; nothing on ROCm / XPU / MPS / CPU; a value already set in the environment is kept | code |
| 4-bit QLoRA | the plan (method qlora) | where bitsandbytes has a 4-bit backend (table above) | LoRA in bf16 / fp16 only, when the model fits | **measured** (NVIDIA GeForce RTX 3070 Laptop GPU, Qwen3-1.7B) |
| carlegid_triton kernels | training_backend: carlegid_triton (or auto) | Triton on a CUDA / ROCm GPU, model types `llama`, `qwen2`, `qwen3`, `mistral` | carlegid_triton without Triton on a CUDA / ROCm GPU: the PyTorch fallback of each kernel; also with CARLEGID_KERNELS=fallback; other model types: no kernel patched | **measured** (NVIDIA GeForce RTX 3070 Laptop GPU, Qwen3-1.7B) |

### carlegid_triton kernels (scripts/training/carlegid_kernels/registry.py)

| Kernel | In carlegid_triton | As recorded in registry.py (2026-11-25) |
| --- | --- | --- |
| `cross_entropy` | on | micro 83 ms vs Liger 268, PyTorch 144; ON by the owner, 2026-11-25 |
| `fp32_logits` | off | to be measured |
| `rmsnorm` | on | micro 0.147 ms vs Liger 0.176, PyTorch 1.52; ON by the owner, 2026-11-25 |
| `rope` | on | micro 0.190 ms vs Liger 0.188, PyTorch 1.16; ON by the owner, 2026-11-25 |
| `swiglu` | on | micro 0.643 ms vs Liger 0.648, PyTorch 1.09; ON by the owner, 2026-11-25 |
| `qlora_linear` | on | 1072 -> 1489 tokens/s end to end; adapter gradients in fp32; NF4 in one launch (nf4.py, same bits): +1.5-1.8% (2026-11-30) |
| `qlora_mlp` | on | gate + up one GEMM, the down GEMM skipped in the recomputation: 1602 -> 1674-1809 tokens/s with qlora_qkv and offload |
| `qlora_qkv` | on | 1465 -> 1531 tokens/s |
| `qk_norm_rope` | on | 2026-11-30, dropout 0.05: 28 layers kept 2178-2211 -> 2219-2225 tokens/s, peak 4671 -> 4386 MB; every layer recomputed 1681-1691 -> 1688-1709, peak 1758 -> 1748 MB; micro 0.96 -> 0.65 ms a layer |
| `varlen` | on | 937 -> 1072 tokens/s: padding-free steps, FlashAttention varlen in place of the masked memory-efficient kernel (200 -> 34 ms of attention a step) |
| `fp32_residual` | off | fixes the bf16 drift of the plain path (0.032 -> 0.005), but with the fused steps the bf16 residual is closer to fp32 truth (0.0038 vs 0.0053) and 8-12% faster: OFF |
| `offload` | on | peak 2127 -> 1819 MB (fp32 residual), 1759 MB (bf16), -2.6% speed |
| `dequant_cache` | on | 2026-11-30, dropout 0.05, exact: 28 layers kept the worker's way 2141-2151 -> 2225-2234 tokens/s (+3.9%), 0 kept 1692-1709 -> 1800 (+5-6%); holds the 2688 MB of 16-bit weights in the VRAM the step leaves idle (peak 4671 -> 6967 MB), given back on OOM; 2026-12-09 PC-1.1: no speed on 8 GB (1863 vs 1861) for 5182 vs 2322 MB: off on cards up to 8 GB (lora_backends, training_dequant_cache auto) |

Not built: `geglu` not measurable here: training is limited to Qwen3-1.7B, which uses SwiGLU (GeGLU is Gemma's activation, a family outside that rule); the gemma model type gets no kernel patched.

Other kinds: embedding runs take a sentence-transformers folder (one of `modules.json`, `config_sentence_transformers.json`, `sentence_bert_config.json`) or an encoder of model type `bert`, `camembert`, `deberta-v2`, `distilbert`, `electra`, `gte`, `modernbert`, `mpnet`, `new`, `nomic_bert`, `roberta`, `xlm-roberta`; voice runs fine-tune piper only; vision runs are a LoRA / QLoRA of a vision-language model (FEAT-10).

## Measured on this machine

From docs/research/2026-11-25-finetuning-backends-measured.md (2026-11-25): NVIDIA GeForce RTX 3070 Laptop GPU, 8 GB, compute capability 8.6, driver 580.178.04; Qwen3-1.7B; QLoRA: NF4, double quantisation, bf16 compute. Head to head, as recorded there (nothing else in this file is a measurement):

| Backend | Tokens/s (runs) | SM MHz | Peak MB | Reserved MB | smi MB | vs peft | vs fp32 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| unsloth | 1626 / 1628 / 1661 | 1395-1410 | 1828 | 1954 | 2382 | 0.0055 | 0.0068 |
| carlegid_triton as shipped | 1567 / 1674 / 1701 / 1792 | 1320-1485 | **1759** | **1914** | **2350-2358** | 0.0059-0.0075 | **0.0038-0.0049** |
| peft (the reference) | 767 / 847 | 1455-1500 | 6718 | 7414 | 7600 | 0 | 0.0071 |
