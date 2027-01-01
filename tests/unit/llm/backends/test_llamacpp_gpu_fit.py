"""
GPU layers of a dense local model (engine/llm/backends/llamacpp/gpu_fit.py, gpu_fit_store.py, server_log.py): what a
llama-server run printed about its memory, the plan of a start (the draft, the adapters, llama.cpp's own --fit), the
retry after an out-of-memory failure and what the starts teach. Pure: no process, no GPU.
"""

from __future__ import annotations

from engine.llm.backends.llamacpp import gpu_fit
from engine.llm.backends.llamacpp.gpu_fit_store import GpuFitStore, fit_key
from engine.llm.backends.llamacpp.profile import ModelProfile, plan_gpu_layers
from engine.llm.backends.llamacpp.server_args import parse_help
from engine.llm.backends.llamacpp.server_log import parse
from engine.llm.context.kv_cache import KvLayout

MB = 1024 * 1024

# The lines llama-server b12359 printed on 25 November (data/llamacpp-server.log)
START_OOM = """0.00.080.963 I srv    load_model: loading model '/models/Qwen3.8-27B-Q8_0.gguf'
0.21.879.331 E ggml_backend_cuda_buffer_type_alloc_buffer: allocating 3596.79 MiB on device 0: cudaMalloc failed: out of memory
0.21.879.425 E ggml_backend_buft_alloc_buffer_n_default: failed to allocate CUDA0 buffer of size 3771502592
0.22.451.459 E llama_model_load: error loading model: unable to allocate CUDA0 buffer
"""
COMPUTE_OOM = """0.00.853.145 W common_fit_params: failed to fit params to free device memory: n_gpu_layers already set by user to 0, abort
0.34.286.840 E ggml_backend_cuda_buffer_type_alloc_buffer: allocating 595.75 MiB on device 0: cudaMalloc failed: out of memory
0.34.286.848 E graph_reserve: failed to allocate compute buffers
"""
REQUEST_OOM = """0.27.935.216 I slot launch_slot_: id  0 | task 0 | processing task, is_child = 0
/__w/llama.cpp/llama.cpp/ggml/src/ggml-cuda/ggml-cuda.cu:113: CUDA error
0.28.086.529 E CUDA error: out of memory
0.28.086.532 E   current device: 0, in function alloc at /__w/llama.cpp/llama.cpp/ggml/src/ggml-cuda/ggml-cuda.cu:653
"""
# Verbosity 4: --fit's memory breakdown tables and the offloaded layers (Ollama's journal, same build family)
FITTED = """cmn  common_fit_a: fitting params to device memory ...
common_memory_breakdown_print: | memory breakdown [MiB] | total   free    self   model   context   compute    unaccounted |
common_memory_breakdown_print: |   - CUDA0 (RTX 3070 Laptop GPU) |  7840 = 1278 + (1045 =   825 +      40 +     179) +        5516 |
common_memory_breakdown_print: |   - CUDA0 (RTX 3070 Laptop GPU) |  7840 = 1278 + (1107 =   885 +      42 +     181) +        5453 |
common_fit_params: successfully fit params to free device memory
load_tensors: offloaded 8/65 layers to GPU
load_tensors: offloaded 2/2 layers to GPU
"""
FIT_HELP = """-ngl,  --gpu-layers, --n-gpu-layers N   max. number of layers to store in VRAM
-fit,  --fit [on|off]                   whether to adjust unset arguments to fit in device memory
-fitt, --fit-target MiB0,MiB1,MiB2,...  target margin per device for --fit
-lv,   --verbosity, --log-verbosity N   Set the verbosity threshold.
"""


def dense(layers: int = 8, layer_mb: int = 400) -> ModelProfile:
    """A dense hybrid model: every 4th layer caches attention (4096 bytes per token at f16)."""
    return ModelProfile(name="m", file_bytes=layers * layer_mb * MB, block_count=layers,
                        layer_bytes=[layer_mb * MB] * layers, output_bytes=600 * MB,
                        kv=KvLayout(global_bytes_per_token=4096.0 * layers / 4, layers=layers, known=True))


# --------------------------------------------------------------------------- #
# What a run printed
# --------------------------------------------------------------------------- #

def test_the_log_tells_an_out_of_memory_failure_and_its_size():
    start = parse(START_OOM)
    assert start.oom and start.failed_mb == 3597 and not start.fit_failed
    compute = parse(COMPUTE_OOM)
    assert compute.oom and compute.failed_mb == 596 and compute.fit_failed
    request = parse(REQUEST_OOM)
    assert request.oom and request.failed_mb == 0
    clean = parse("0.26.284.805 I srv    load_model: initializing, n_slots = 1, n_ctx_slot = 65536\n")
    assert not clean.oom and clean.layers is None and clean.compute_mb == 0
    recovered = parse("CUDA pool[0]: alloc of 12.00 MiB failed, flushing 40.00 MiB of cached buffers and retrying\n")
    assert not recovered.oom and recovered.failed_mb == 13                             # llama.cpp recovers from it


def test_the_log_tells_the_layers_and_the_compute_llama_cpp_measured():
    fitted = parse(FITTED)
    assert not fitted.oom and fitted.layers == 8 and fitted.compute_mb == 181          # the main model, last table
    lines = parse("llama_context:      CUDA0 compute buffer size =   595.75 MiB\n"
                  "llama_context:  CUDA_Host compute buffer size =   140.02 MiB\n")
    assert lines.compute_mb == 595                                                     # the GPU's only


# --------------------------------------------------------------------------- #
# The plan of a start
# --------------------------------------------------------------------------- #

def test_the_draft_counts_its_gpu_tensors_and_its_kv_cache_not_its_embeddings():
    draft = ModelProfile(name="d", block_count=65, layer_bytes=[0] * 64 + [228 * MB], output_bytes=682 * MB,
                         kv=KvLayout(global_bytes_per_token=4096.0, layers=65, known=True))
    assert gpu_fit.draft_gpu_bytes(draft, 65536, 1680 * MB) == (228 + 682 + 256) * MB   # f16 KV of its one layer
    assert gpu_fit.draft_gpu_bytes(None, 65536, 1680 * MB) == 1680 * MB                # header unread: its file


def test_the_adapters_and_the_runtime_margin_cost_layers():
    profile, free = dense(), 4800
    bare = gpu_fit.plan(profile, free, 8192, 4096, "q8_0", 1024, gpu_fit.GpuNeeds(), False)
    with_lora = gpu_fit.plan(profile, free, 8192, 4096, "q8_0", 1024, gpu_fit.GpuNeeds(lora_bytes=8 * 400 * MB),
                             False)
    assert with_lora.layers < bare.layers and with_lora.lora_share_mb == with_lora.layers * 400
    # the old estimate (no runtime margin) put more layers than the new one on the same VRAM
    assert plan_gpu_layers(profile, free, 4096, "q8_0", 1024) > bare.layers
    learned = gpu_fit.plan(profile, free, 8192, 4096, "q8_0", 1024, gpu_fit.GpuNeeds(extra_mb=800), False)
    assert learned.layers == bare.layers - 2
    seeing = gpu_fit.plan(profile, free, 8192, 4096, "q8_0", 1024, gpu_fit.GpuNeeds(projector_bytes=800 * MB), False)
    assert seeing.layers == bare.layers - 2                                            # a projector on the GPU


def test_a_build_with_fit_lets_llama_cpp_choose_keeping_what_it_does_not_count():
    features = parse_help(FIT_HELP)
    assert gpu_fit.fit_capable(features) and not gpu_fit.fit_capable(parse_help("-ngl N\n"))
    needs = gpu_fit.GpuNeeds(lora_bytes=8 * 100 * MB, extra_mb=300)
    planned = gpu_fit.plan(dense(), 3000, 8192, 4096, "q8_0", 1024, needs, True)
    estimate = plan_gpu_layers(dense(), 3000, 4096, "q8_0", 1024, 0, 100 * MB)
    assert planned.fit and planned.fit_target_mb == 1024 + estimate * 100 + 300
    assert gpu_fit.plan_args(planned, features) == ["--fit", "on", "--fit-target", str(planned.fit_target_mb),
                                                    "--log-verbosity", "4"]
    forced = gpu_fit.GpuPlan(5)
    assert gpu_fit.plan_args(forced, parse_help("-ngl N\n")) == ["-ngl", "5"]          # only what the build lists


def test_the_retry_drops_layers_for_the_failed_allocation_never_above_what_worked():
    assert gpu_fit.retry_layers(10, 12, 450) == 9                  # a small pool allocation: one layer fewer
    assert gpu_fit.retry_layers(9, 3597, 450) == 3                 # a whole weights buffer: at most half counted
    assert gpu_fit.retry_layers(10, 12, 450, worked=7) == 7        # the count that last worked
    assert gpu_fit.retry_layers(1, 600, 450) == 0                  # CPU only


# --------------------------------------------------------------------------- #
# What the starts teach
# --------------------------------------------------------------------------- #

def test_the_store_learns_from_failures_and_measured_room(tmp_path):
    file = tmp_path / "fit.json"
    store, key = GpuFitStore(file), fit_key("m", "/bin/llama-server@1", 65536, "q8_0", "/d/mtp.gguf", 4)
    assert key == "m|/bin/llama-server@1|65536|q8_0|mtp.gguf|4" and store.get(key) == {}
    store.failed(key, 10, 450, 8192)
    assert store.get(key)["extra_mb"] == 450 and store.get(key)["failed_layers"] == 10
    store.worked(key, 9, 100, 450, 8192, compute_mb=600)            # less than SAFETY_MB left: more careful
    assert store.get(key)["extra_mb"] == 450 + gpu_fit.SAFETY_MB - 100 and store.get(key)["compute_mb"] == 600
    store.worked(key, 9, gpu_fit.SAFETY_MB + 500, 450, 8192)        # room for one more layer: one layer less margin
    assert store.get(key)["extra_mb"] == 606 - 450 and store.get(key)["worked_layers"] == 9
    store.failed(key, 9, 10_000, 8192)
    assert store.get(key)["extra_mb"] == gpu_fit.max_extra_mb(8192)  # capped
    assert GpuFitStore(file).get(key)["extra_mb"] == gpu_fit.max_extra_mb(8192)       # persisted
    file.write_text("{not json")
    assert GpuFitStore(file).get(key) == {}                         # unreadable: sized from scratch
