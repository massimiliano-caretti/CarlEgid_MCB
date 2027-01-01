"""Model servers and model choice: Ollama, llama.cpp, steering, router, residency, editor completion, virtual context."""

from __future__ import annotations

from dataclasses import dataclass, field




@dataclass
class OllamaSettings:
    base_url: str = "http://127.0.0.1:11434"
    default_model: str = "qwen3.5:4b"
    vision_model: str = "qwen3.5:4b"
    title_model: str = "qwen3.5:4b"
    vision_model_quality: str = "qwen3-vl:8b"
    vision_quality_min_vram_mb: int = 6500
    # vision_owner_framing: every request to the vision model says the image is the asking user's own (their screen,
    # webcam, paper) so text, numbers and formulas are transcribed; a refusal is retried once with a stronger framing,
    # then reported as a refusal (engine/assistant/vision_service.py). Off = the vision requests are byte-identical
    vision_owner_framing: bool = True
    num_ctx: int = 16384                # context when the adaptive window cannot decide (model size unknown)
    keep_alive: str = "30m"             # how long Ollama keeps a model loaded after the last request
    # A turn that starts after keep_alive since the chat's last request (the model was unloaded: the whole prompt is
    # re-read anyway) drops the past turns' notes, with their old time, state and memories, at no cost
    # (engine/llm/context/context_builder/window.drop_cold_notes). false = they stay until a compaction (as before)
    cold_drops_past_notes: bool = False
    # latest_note_only: EVERY turn drops the past turns' notes, not only a cold one. Measured
    # (lfm2.5:8b): 12 past notes, each with another "my own state right now", were 54% of a 40k-token prompt (the 15%
    # share rule never fired below 70% of the window); the model read twelve selves. The cost: a turn right after
    # another re-reads the prompt (about 4 s more on that model) instead of extending its cache
    latest_note_only: bool = False
    gpu_layers: int | str = "auto"
    request_timeout_s: float = 900
    # Adaptive context window (engine/llm/residency/memory_planner/): the largest context whose KV cache keeps on the GPU
    # the layers that fit there anyway, capped by the model maximum and by a quality cap per model size
    adaptive_context: bool = True
    # Quality cap: billions of parameters (up to) -> max tokens; "any" = every larger model
    context_caps: dict[str, int] = field(default_factory=lambda: {"14": 65536, "any": 131072})
    cpu_max_reread_s: float = 90        # CPU only: a full re-read of the context stays under this (measured speed)
    max_reread_s: float = 60            # with a GPU: the same from the MEASURED prompt speed only (0 = no limit)
    context_vram_reserve_mb: int = 0    # VRAM kept free beside the model; 0 = automatic (512 MB + 5% of the VRAM)
    # G1.2 (docs/plans/PLAN_CODING_BEAT_OPENHANDS.md): the headroom above the turn's need never takes the context past the
    # largest one that keeps the WHOLE model on the GPU (measured loads first, else the estimate); when even the need
    # does not fit whole, the need itself. Measured 2026-12-12: 49152 tokens left 15% of the 9B on the CPU (31.9 tok/s
    # against 42.5). false = the headroom wins (as before)
    context_whole_on_gpu: bool = True
    # A card other programs use too (engine/llm/residency/shared_card.py): a load split because the card was taken no
    # longer teaches a wrong size or a ceiling for the free card, and the model comes back whole when there is room
    context_shared_card: bool = True
    # num_ctx never above the model's maximum; a prompt that cannot fit it is refused with a clear message instead of
    # being silently cut at its start by Ollama (engine/llm/context/call_context.py). false = no cap, no refusal (as before)
    context_overflow_guard: bool = True
    # The learned per-model correction of the token estimate is kept in data/token_calibration.json across restarts
    persist_token_calibration: bool = True
    # Small models at 4 bits or less (engine/llm/residency/precision.py): suggest = never changed, advice in the log and
    # the doctor | prefer = the installed higher-precision variant of the same model that fits | off. Never a download
    precision_variant: str = "suggest"
    # Ollama's limit of models loaded at once (OLLAMA_MAX_LOADED_MODELS of the Ollama SERVER): None = detected
    # (engine/llm/residency/ollama_limits.py: the systemd override, the server's environment, CarlEgid's own, else 3);
    # a positive integer overrides it, for a remote or containerised Ollama whose environment cannot be read
    max_loaded_models: int | None = None


@dataclass
class LlamaCppSettings:
    """Optional llama.cpp backend for MoE models larger than the VRAM (engine/llm/backends/llamacpp/). Off by default."""
    binary: str = ""                    # path of llama-server ("" = look it up on the PATH); never installed by CarlEgid
    # UNS-29: with binary "", the present build that suits this computer's accelerator (engine/llm/backends/llamacpp/
    # builds.py): auto, or a backend (cuda, rocm, vulkan, sycl, metal, openvino, cpu). Never downloaded; a missing build
    # is named in Settings > Models with its official release asset
    accelerator: str = "auto"
    build_dirs: list[str] = field(default_factory=list)   # folders holding unpacked llama.cpp builds (3 levels down)
    models: list[str] = field(default_factory=list)   # opted-in Ollama models (also toggled in Settings > Models)
    port: int = 0                       # 0 = a free local port
    context: int = 0                    # 0 = ollama.num_ctx (raised when a request needs more)
    # The context of a MoE follows what the request needs (+ a margin) and grows only while that costs no expert layer
    # on the GPU (KV cache VRAM pushes experts to the CPU and slows generation). false = the planner's context (as before)
    context_for_speed: bool = True
    n_cpu_moe: int | str = "auto"       # "auto" = computed from the free VRAM; a number = layers whose experts stay in RAM
    # llama.cpp's op offload (prompt batches copy RAM experts to the GPU): auto = --no-op-offload only when experts stay
    # in RAM and the copies would not fit (a looped MoE's loop layers, engine/llm/backends/llamacpp/profile.py);
    # on = never passed; off = always passed (when this llama-server lists it)
    op_offload: str = "auto"
    cache_type: str = "q8_0"            # KV cache type (f16, q8_0, q4_0)
    flash_attn: bool = True
    parallel: int = 1                   # slots: 1 = the whole context for each request (others queue)
    # With parallel >= 2: one KV pool shared by the slots (--kv-unified, only when this build's --help lists it),
    # sized context + the light slot's reserve (server.light_lane_slot_ctx) instead of parallel x context; each slot
    # capped at the context (--kv-unified-per-slot). false = a full KV cache per slot (as before). kv_pool.py
    kv_unified: bool = False
    threads: int = 0                    # 0 = llama.cpp default
    # P3-17: a bounded search of -t / -tb / -ub measured on this machine, one candidate per NATURAL server start on an
    # idle CPU, persisted per machine fingerprint + model (data/llamacpp_calibration.json); a candidate that fails to
    # start falls back to the incumbent at once. Options set by the user are never searched. false = as before
    self_calibration: bool = False
    vram_reserve_mb: int = 0            # 0 = automatic (max(1 GB, 8% of the VRAM))
    # GPU layers of a local dense model with n_gpu_layers auto (engine/llm/backends/llamacpp/gpu_fit.py): auto =
    # llama.cpp's own --fit when this build lists it (it measures the model, its KV cache, compute buffers and draft),
    # keeping free the reserve, the adapters' share and what earlier out-of-memory failures taught; off = CarlEgid's
    # estimate as -ngl. Either way an out-of-memory start or first request is retried once with fewer layers
    fit: str = "auto"
    idle_timeout_s: float = 600         # the server is stopped after this much inactivity (0 = never)
    # A call to ANOTHER model on Ollama whose load needs the VRAM the idle server holds stops the server first (as
    # Ollama evicts an idle model); never while one of its own requests runs, never for a small call that fits beside
    # it. false = the server keeps its VRAM until its idle timeout (as before)
    yield_to_ollama: bool = True
    # A running turn that sent a request to the server keeps it: no idle stop and no VRAM given to another model
    # between two steps (a tool may run for minutes while the server is idle). false = idle timeout and yield as before
    hold_during_turn: bool = True
    # A server started inside a turn plans its context for the turn's usual growth (learned per model: the request's
    # need + the 90th percentile of how much past turns grew past their first prompt), so the turn does not restart it
    # with a cold re-read; fewer expert layers on the GPU from the start, bounded by that growth. false = need x 1.25
    pin_turn_context: bool = True
    # The same model restarted for a larger context: the slot's prompt cache is saved before the stop and restored
    # after the start (POST /slots/0, when the build lists --slot-save-path) instead of a cold re-read. false = re-read
    save_slot_on_restart: bool = True
    startup_timeout_s: float = 300
    request_timeout_s: float = 900
    extra_args: list[str] = field(default_factory=list)
    # UNS-17 switches (engine/llm/backends/llamacpp/switches.py, Settings > llama.cpp switches), each passed only with
    # the option this llama-server lists; the defaults add nothing. extra_args still come last and win
    mmap: str = "auto"                  # auto | on | off | direct (DirectIO): how the GGUF is read into memory
    mlock: bool = False                 # keep the model in RAM (never swapped)
    cache_ram_mb: int | str = "auto"    # prompt cache in RAM: auto = llama.cpp's default, -1 = no limit, 0 = off, N MiB
    ctx_checkpoints: int | str = "auto"  # context checkpoints per slot: auto = llama.cpp's default, N (0 = none)
    vision: bool = True                 # a local model's projector (local_models.<name>.mmproj) is loaded when set
    mmproj_offload: bool = True         # the projector on the GPU (false = on the CPU, its VRAM left to the layers)
    # Speculative decoding (only the options the installed llama-server lists in --help): auto | off. A draft model
    # (GGUF path or Ollama model name) is used when set, else prompt-lookup n-gram speculation when supported
    speculative: str = "auto"
    draft_model: str = ""
    draft_max: int = 0                  # most tokens drafted per step (0 = llama.cpp default)
    # INF-6: prompt-lookup n-gram speculation chosen by the kind of the turn that STARTS the server (b12359 has no
    # per-request switch): on for code-edit and quoting turns, off for free chat; a model's own draft (MTP) is
    # never changed and no restart happens for it (speculation_kind.py). false = as before (speculative alone)
    speculation_per_turn: bool = False
    # The drafter rule (Strata's, engine/llm/speeds/drafter_gain.py): while the GPU is free, the engine calibration
    # (engines.calibration, its idle rules and GPU lease; with engines.selector off only for a local model that declares
    # a draft) measures a llama.cpp model's speculation (a draft file such as DFlash2, its MTP head, n-grams) with and
    # without it on chat, code, code-edit and quoting turns (a /v1 request with tools counts as code); a start
    # keeps it only for the kinds where it was at least draft_min_gain faster in generated tokens/s, and does not load
    # it when it loses on every kind (its VRAM goes to the experts). Not measured yet = as configured. false = as before
    draft_rule: bool = True
    draft_min_gain: float = 0.10        # 0.10 = at least 10% faster
    # Plain GGUF models served without Ollama (engine/llm/backends/llamacpp/local_models.py): name -> {gguf, adapters:
    # {key: path}, default_adapter, draft: {type, path}, n_gpu_layers: auto | N, thinking, context, mmproj, same_as:
    # the Ollama model it is another file of (the engine selector's llama.cpp engine for that model)}. {} = none
    local_models: dict[str, dict] = field(default_factory=dict)


# The commands tested on this machine (docs/CLIENTS.md "Choosing the engine"); {host} and {port} come from the url
COLIBRI_START_COMMAND = ("cd ~/colibri/c && /usr/bin/python3 ./coli serve --model {model_path} --host {host} "
                         "--port {port} --model-id {model_id} --ctx 16384 --gpu auto --auto-tier")
VLLM_START_COMMAND = ("~/miniforge3/envs/carlegid_vllm/bin/vllm serve {model_path} --host {host} --port {port} "
                      "--served-model-name {model_id} --gpu-memory-utilization 0.85 --max-model-len 8192 "
                      "--enable-auto-tool-choice --tool-call-parser hermes --reasoning-parser qwen3")
# Strata's Terminal finds its engine through the run config ("exe"): no environment variable is needed. --offline: no
# MCP / tool subprocesses of its own and no remote image fetches (CarlEgid does the tools)
STRATA_START_COMMAND = "~/strata/bin/strata serve --profile {model_path} --host {host} --port {port} --offline"


@dataclass
class EnginesSettings:
    """
    The engine selector (engine/llm/engines/): for each chat model "auto" or a manual engine among Ollama, llama.cpp
    (CarlEgid's llama-server), colibrì, vLLM and Strata, chosen per user (GET/PUT /api/models/{model}/engine). Off =
    every turn exactly as before, no preference read, no engine started. With it on, "auto" is still today's choice
    until a calibration of this machine exists (engine/llm/engines/routing.py choose_engine).

    calibration (block E2, engine/llm/engines/calibration.py; only with the selector on): while the GPU stays free,
    the engines that serve the same weights of a model in use are measured (a short benchmark each); a clearly faster
    one is PROPOSED to the owner (GET /api/engines/proposals) and nothing changes until he accepts it.
    """
    selector: bool = False
    start_timeout_s: float = 600              # a started colibrì / vLLM / Strata must answer GET /health within this
    stop_timeout_s: float = 20                # after SIGINT, then as much again after SIGTERM (Strata's /unload wait)
    calibration: bool = True                  # with the selector on at start: measure the engines while the GPU is free
    calibration_idle_s: float = 600           # the GPU free (no turn, generation, job or other program) this long first
    calibration_max_age_days: float = 30      # a measure older than this is taken again
    calibration_repeats: int = 3              # rounds of the warm prompts per engine (medians and p95; 1..10)
    calibration_cold_runs: int = 2            # loads from cold per engine (the switch's median and p95; 1..5)
    # RT-2 (engine/llm/engines/coordinator.py): one runtime coordinator for every engine (states, capabilities, requests
    # and turns counted per runtime, drained before a release, releases confirmed by the runtime and the free VRAM,
    # "not released" re-plans, rollback, process identity). False = the lifecycle and routing exactly as before
    runtime_coordinator: bool = False
    # the quiet benchmark mode (engine/llm/residency/quiet.py: no background model work, scheduled jobs wait) is on
    # while another program holds one of these lock files (a GPU trial's lock). [] = only a bench's explicit hold
    quiet_lock_files: list[str] = field(default_factory=list)
    # RT-6 (engine/llm/engines/total_time.py, total_time_select.py, turn_workload.py): "auto" decides on the turn's
    # total time on each engine the owner accepted (queue, release, load, prompt, generation, likely restarts; the
    # prompt and answer sizes of the turn, hysteresis and a minimum residency), every decision in the turn's trace.
    # False = the rule of block E2 exactly as before (decode 15% faster, 400 tokens assumed)
    total_time_selector: bool = False
    # RT-5 (engine/llm/engines/load_profile.py): every start of a server CarlEgid runs (llama-server, colibrì, vLLM,
    # Strata) measured from the page cache to its first request (it only reads). False = not measured
    load_profile: bool = True
    # RT-5 (engine/llm/engines/page_cache_warm.py): while CarlEgid is idle, the GGUFs whose loads read them from the
    # disk kept in the page cache, the most loaded first, within page_cache_budget_mb, stopped at once by a chat or a
    # request, never under page_cache_reserve_mb of free memory or under memory pressure. False = never read
    page_cache_warm: bool = False
    page_cache_budget_mb: int = 24576         # the page cache the warmed files may take (whole files)
    page_cache_reserve_mb: int = 8192         # the free memory (MemAvailable) warming always leaves
    page_cache_idle_s: float = 300            # CarlEgid idle this long before a warming pass
    # RT-7 (engine/llm/engines/keep_alive.py): Ollama's keep_alive and llama-server's idle stop follow the model's
    # measured returns, load time, size and the memory pressure. False = ollama.keep_alive / llamacpp.idle_timeout_s
    adaptive_keep_alive: bool = False
    # RT-7 (engine/llm/engines/chat_growth.py): a llama-server start inside a chat plans for the chat's measured growth
    # per turn over predict_growth_turns turns (the old plan when it does not fit). False = as before
    predict_context_growth: bool = False
    predict_growth_turns: int = 3
    # RT-7 (engine/llm/backends/llamacpp/slot_keep.py): a model's slot cache saved when its server stops for another
    # model or idleness and restored when it starts again with the same weights, template, build and parameters,
    # when the measured re-read is longer than the save. False = re-read
    slot_across_swaps: bool = False
    # RT-7 (engine/llm/residency/coexistence.py): the embedding model and the reranker on the GPU beside the
    # llama-server when their measured size + cache + its reserve fit the free VRAM. False = on the CPU beside it
    small_model_coexistence: bool = False
    # RT-8 (engine/llm/engines/native_suspend.py; with runtime_coordinator on): the GPU given back by the cheapest native
    # action of each engine by measured costs (llama-server's sleep, Strata's unload, or the stop; vLLM is only
    # stopped: its sleep needs its development API), the wake timed. False = llama-server's command line, the releases
    # and the stops exactly as before
    native_suspend: bool = False
    # RT-9 (engine/llm/engines/throughput.py; each off = byte-identical command lines and behaviour): llama-server in
    # llama.cpp's router mode (llamacpp/router_host.py), slots from the measured headroom and KV (adaptive_slots.py), a
    # drafter per turn kind by its measured net gain with its VRAM (speeds/drafter_net.py), the last good options of a
    # bounded search run only by RT-10 or the calibration (param_tuner.py, calibration_params.py)
    llamacpp_router: bool = False
    adaptive_parallel: bool = False
    drafter_per_task: bool = False
    param_autocalibration: bool = False

    @property
    def throughput(self) -> bool:
        """Any of RT-9's switches on (engine/llm/engines/throughput.py is imported only then)."""
        return bool(self.llamacpp_router or self.adaptive_parallel or self.drafter_per_task
                    or self.param_autocalibration)

    @property
    def memory_reuse(self) -> bool:
        """Any of RT-7's engine switches on, or RT-8's with the coordinator (engine/llm/engines/memory_reuse.py is
        imported only then)."""
        return bool(self.adaptive_keep_alive or self.predict_context_growth or self.slot_across_swaps
                    or self.small_model_coexistence or (self.native_suspend and self.runtime_coordinator))


@dataclass
class ColibriSettings:
    """
    remote_models.colibri (C1a, docs/research/2026-12-07-colibri-compared.md): a colibrì server (`coli serve`) running
    on THIS computer as one more local backend, models "<model>@colibri". Off by default. The address must be loopback
    (anything else is refused: it never becomes a remote provider by mistake); colibrì holds its own GPU / RAM
    (engine/llm/backends/openai_compatible/colibri.py says what CarlEgid does about it).
    """
    enabled: bool = False
    url: str = "http://127.0.0.1:8000/v1"     # coli serve's OpenAI-compatible base (loopback only)
    api_key_env: str = ""                     # the environment variable holding the key (COLI_API_KEY); "" = no key
    context_window: int = 0                   # tokens; 0 = from its model list, else ollama.num_ctx
    timeout_s: float = 600                    # seconds between two streamed pieces (big models stream from disk)
    # The engine selector (engines.selector, engine/llm/engines/lifecycle.py) may start and stop a colibrì server of
    # its own: this command, {model_path} {model_id} {host} {port} filled in (host and port from `url`), run without a
    # shell (a leading "cd DIR &&" is its working folder). model_path: a .colibri folder (`coli import` of a GGUF), or
    # a folder holding several; model_id: the name it serves ("" = the folder's name). "" = never started by CarlEgid
    start_command: str = COLIBRI_START_COMMAND
    model_path: str = ""
    model_id: str = ""


@dataclass
class VllmSettings:
    """
    remote_models.vllm: a vLLM server (`vllm serve`) running on THIS computer as one more local backend, models
    "<model>@vllm" (its --served-model-name). Off by default. The same rules as colibrì (loopback only, nothing leaves
    the computer); vLLM reserves its VRAM when it starts (engine/llm/backends/openai_compatible/vllm.py).
    """
    enabled: bool = False
    url: str = "http://127.0.0.1:8787/v1"     # vllm serve --host 127.0.0.1 --port 8787 (loopback only)
    api_key_env: str = ""                     # the environment variable holding its --api-key (VLLM_API_KEY); "" = none
    context_window: int = 0                   # tokens, when its model list reports none (vLLM lists max_model_len);
                                              # 0 = ollama.num_ctx
    timeout_s: float = 300                    # seconds between two streamed pieces
    vision: bool = False                      # images sent as image_url parts (a multimodal model only)
    # The engine selector may start and stop a vLLM server of its own (as remote_models.colibri.start_command):
    # model_path a Hugging Face folder (safetensors / compressed-tensors), model_id its --served-model-name ("" = the
    # folder's name). "" model_path = never started by CarlEgid
    start_command: str = VLLM_START_COMMAND
    model_path: str = ""
    model_id: str = ""


@dataclass
class StrataSettings:
    """
    remote_models.strata: a Strata server (`strata serve`) running on THIS computer as one more local backend, models
    "<model>@strata" (the run config's model_name). Off by default. The same rules as colibrì (loopback only, nothing
    leaves the computer); Strata holds its own VRAM and gives it back on POST /unload, keeping the server
    (engine/llm/backends/openai_compatible/strata.py).
    """
    enabled: bool = False
    url: str = "http://127.0.0.1:8797/v1"     # strata serve --host 127.0.0.1 --port 8797 (loopback only)
    api_key_env: str = ""                     # the environment variable holding its key (STRATA_API_KEY); "" = none
    context_window: int = 0                   # tokens, when its model list reports none (Strata lists its context);
                                              # 0 = ollama.num_ctx
    timeout_s: float = 600                    # seconds between two streamed pieces (the first request loads the model)
    vision: bool = False                      # images sent as image_url parts (a run config with images on only)
    # The engine selector may start and stop a Strata server of its own (as remote_models.colibri.start_command):
    # model_path a run config (strata-<model>.json, written by `strata launch` into ~/.local/share/strata/install) or a
    # folder of them; model_id the name it serves ("" = the run config's model_name). "" = never started by CarlEgid
    start_command: str = STRATA_START_COMMAND
    model_path: str = ""
    model_id: str = ""
    # The owner's word that a run config whose model file is a Strata pack (.strata: another quantisation) is another
    # file of a model CarlEgid already has: {"<Strata model name>": "<Ollama or llamacpp.local_models name>"}. Its
    # measures and proposals then say that the file and the quantisation differ (identity.py). {} = none
    same_as: dict[str, str] = field(default_factory=dict)


LOCAL_SERVER_SETTINGS = {"colibri": ColibriSettings, "vllm": VllmSettings,   # remote_models.<name>: local_server.py
                         "strata": StrataSettings}


def local_server_settings(name: str, value):
    """remote_models.<name> of a local server (a dict, None or the object) as its settings object; unknown keys
    raise."""
    kind = LOCAL_SERVER_SETTINGS[name]
    if value is None:
        return kind()
    if isinstance(value, dict):
        unknown = sorted(set(value) - set(kind.__dataclass_fields__))
        if unknown:
            raise ValueError(f"Unknown settings in remote_models.{name}: {', '.join(map(str, unknown))}")
        return kind(**value)
    return value


def colibri_settings(value) -> ColibriSettings:
    """remote_models.colibri (a dict, None or the object) as its settings object; unknown keys raise."""
    return local_server_settings("colibri", value)


def vllm_settings(value) -> VllmSettings:
    """remote_models.vllm (a dict, None or the object) as its settings object; unknown keys raise."""
    return local_server_settings("vllm", value)


def strata_settings(value) -> StrataSettings:
    """remote_models.strata (a dict, None or the object) as its settings object; unknown keys raise."""
    return local_server_settings("strata", value)


@dataclass
class RemoteModelsSettings:
    """
    The user's OpenAI-compatible endpoints as main chat models (engine/llm/backends/openai_compatible). Off by default.
    endpoints: name -> {base_url, models, list_models, context_window, router, network_users, tools, vision,
    timeout_s} (engine/core/settings/integration_sections.py RemoteEndpointSection); their models are listed as
    "<model>@<name>". The address and the API key live in the secret store (engine/integrations/remote_model_secrets.py).
    """
    enabled: bool = False
    endpoints: dict[str, dict] = field(default_factory=dict)
    # UNS-27: the panel's provider connections (Settings > Models > Remote providers, owner only; the API key in the
    # secret store). Independent of `enabled`; never picked by the router, never for network users, other accounts or
    # a person unless the owner assigns the model (engine/llm/backends/openai_compatible/providers.py)
    anthropic: bool = False             # Anthropic's own Messages API: models "<model>@anthropic"
    openrouter: bool = False            # OpenRouter (OpenAI-compatible): models "<model>@openrouter"
    # C1a: a colibrì server on this computer (loopback only, off by default): models "<model>@colibri"
    colibri: ColibriSettings = field(default_factory=ColibriSettings)
    # a vLLM server on this computer, the same rules (loopback only, off by default): models "<model>@vllm"
    vllm: VllmSettings = field(default_factory=VllmSettings)
    # a Strata server on this computer, the same rules (loopback only, off by default): models "<model>@strata"
    strata: StrataSettings = field(default_factory=StrataSettings)

    def __post_init__(self):
        self.colibri = colibri_settings(self.colibri)
        self.vllm = vllm_settings(self.vllm)
        self.strata = strata_settings(self.strata)


@dataclass
class ModelFoldersSettings:
    """
    UNS-27: Hugging Face model folders (safetensors) and MLX folders in paths.models_dir (engine/llm/loaders). A
    safetensors folder is converted ONCE to a GGUF beside it, on the owner's consent, then served like any local GGUF;
    MLX runs only on macOS with Apple silicon and mlx-lm installed. Nothing is installed or downloaded.
    """
    scan: bool = False                  # list the convertible folders in the model menu (the panel lists them anyway)
    gguf_type: str = "q8_0"             # default output: f16 | bf16 | q8_0 (converter) | Q4_K_M ... (llama-quantize)
    low_priority: bool = True           # the conversion runs at the lowest CPU / disk priority (chat first)
    converter: str = ""                 # llama.cpp's convert_hf_to_gguf.py ("" = searched beside llama-server, $LLAMA_CPP_DIR)
    converter_python: str = ""          # Python with torch + transformers for it ("" = searched among the environments)
    mlx: bool = False                   # MLX folders as chat models (macOS on Apple silicon only)
    mlx_python: str = ""                # Python with mlx-lm ("" = this interpreter, else a sibling environment)
    mlx_idle_timeout_s: float = 600     # the MLX server stops after this much inactivity (frees the unified memory)
    mlx_startup_timeout_s: float = 300


@dataclass
class SteeringSettings:
    """Optional directional steering backend for Hugging Face models (engine/llm/activation_steering). Off by default."""
    python: str = ""                    # Python of the worker (needs torch + transformers); "" = auto-detected
    models: list[dict] = field(default_factory=list)   # steered models (also managed in Settings > Steering)
    directions_dir: str = ""            # folder of the direction files (.f32, .npy, .safetensors) ("" = <data_dir>/steering)
    port: int = 0                       # 0 = a free local port
    idle_timeout_s: float = 600         # the worker is stopped after this much inactivity (0 = never)
    startup_timeout_s: float = 600      # start + model load
    request_timeout_s: float = 900
    vram_reserve_mb: int = 0            # 0 = automatic (max(512 MB, 5% of the VRAM))
    max_new_tokens: int = 2048          # when the request does not set num_predict
    # INF-9 (engine/llm/activation_steering/nf4_keep.py): layers a 4-bit (NF4) steered or arena model keeps in bf16.
    # vproj_downproj (or v_proj_down_proj) = every v_proj / down_proj (Qwen3-1.7B: KLD 0.141 -> 0.079, +588 MB),
    # edge_layers = the first and last two layers; applied only when the extra memory is free, else plain NF4
    # (logged); Settings > Steering shows the VRAM with the kept layers. off = plain NF4
    nf4_keep_bf16: str = "off"   # vproj_downproj once its decode-speed run is measured (INF-9)
    # INF-7 (engine/llm/activation_steering/decode_loop.py): own = the worker's answers (steered chats, a run served
    # through PyTorch, the evaluation gate) decoded by CarlEgid's own loop: static KV cache, the whole decode step in
    # one CUDA graph, the 4-bit GEMV called directly; any error goes back to the current path (logged once).
    # off = transformers' step, as before. Off until scripts/bench/inf7_decode_bench.py is run on the GPU
    decode_loop: str = "off"
    # INF-8 (engine/llm/activation_steering/int4_gemv.py), with decode_loop own: a 4-bit model's decoder linears
    # also in INT4 (from the model's 16-bit files) for an INT4 x int8 Triton GEMV. Off until its GPU run
    decode_int4: bool = False


@dataclass
class RouterSettings:
    enabled: bool = True
    fast_model: str = "qwen3.5:4b"
    agent_model: str = "qwen3.5:9b"
    outcome_escalation: bool = True       # a fast-model answer regenerated / corrected by the user, or a failed fast
    # A coding turn ("auto" model) goes to the agent model from its first step, not after a failed fast turn; a model
    # chosen by the user, fast effort and cost-aware routing (performance.cost_aware_routing) still win. False = the
    # keyword / classifier routing as before
    coding_to_agent_model: bool = True
    # A personal conversation turn the router gives to the fast model ("auto" model: a greeting, "che fai adesso?")
    # goes to this model when it is installed; images, the camera or the microphone keep the fast model, which sees
    # images. "" = the fast model as before. 2026-11-03: the 4b model's short answers were the source of many
    # errors
    conversation_model: str = ""
    # network_uses_loaded_model: a user connected from the network, with the model on Auto,
    # uses the chat model already loaded, never one loaded for him (this computer serves them: its memory and heat).
    # False = the usual route (as before)
    network_uses_loaded_model: bool = False


@dataclass
class ResidencySettings:
    """Model residency (engine/llm/residency/residency.py): auxiliary models never evict the loaded model."""
    enabled: bool = True                     # False = auxiliary work always uses its configured model (old behaviour)
    idle_seconds: float = 45                 # deferred auxiliary work runs after this long without an active turn
    warm_up_default_model: bool = True       # at start-up, load the default model in the background
    # D86 (engine/llm/residency/residency.py "chat cache"): side calls never wipe the prompt cache of an active chat
    defer_side_calls: bool = True            # side calls on the chat's model wait until the chat is quiet
    chat_quiet_seconds: float = 0            # 0 = adaptive (the user's usual reply gap, idle_seconds..600 s)
    extend_chat_prefix: str = "auto"         # auto = continuation of the chat prefix on full-attention models | off
    second_slot: str = "auto"                # auto = OLLAMA_NUM_PARALLEL >= 2: side calls use the other slot | off
    suggestions_keep_cache: bool = True      # follow-up suggestions skipped while they would wipe the chat's cache
    side_calls_yield: bool = True            # a side call in flight stops for a chat turn (engine/llm/residency/side_calls.py)
    # A side call of the turn (agentless, reviewer) overwrote the chat's prompt in its single slot: read it again once
    # in the background after the turn, so the next message starts warm. auto | off (off = no extra request)
    rewarm_chat_cache: str = "auto"
    external_wait_s: float = 300.0           # another program's model in use: wait at most this long (0 = never)
    prewarm_on_open: bool = False            # PC-2.4: an editor chat panel that opens loads the next turn's model
                                             # (only while idle; never evicts or unloads: editor_prewarm.py)
    prepare_on_choice: bool = True           # the model chosen in the page is loaded at once (engine/app/model_choice.py)

@dataclass
class EditorCompletionSettings:
    """
    Inline tab completion of the VS Code extension (engine/integrations/editor_completion.py): fill-in-the-middle
    with a small installed model that supports it; never evicts the loaded model (residency policy).
    """
    enabled: bool = True                     # False = the endpoint always answers "disabled"
    model: str = "auto"                      # auto = the smallest installed FIM-capable model; or a model name
    use_resident: bool = True                # the loaded model may complete when it supports FIM and nothing else fits
    max_tokens: int = 64                     # tokens of one completion
    max_lines: int = 8                       # lines of a multi-line completion (at an empty line)
    prefix_chars: int = 3000                 # text before the cursor sent to the model at most
    suffix_chars: int = 1000                 # text after the cursor at most
    related_chars: int = 1200                # snippets of other open files (all together) at most
    temperature: float = 0.1
    num_ctx: int = 4096                      # context a completion model is loaded with (when it is not loaded yet)
    timeout_s: float = 4.0                   # a loaded model; the first request (model loading) gets load_timeout_s
    load_timeout_s: float = 60.0
    cache_entries: int = 256


@dataclass
class WebSettings:
    """
    fetch_webpage (RG-4, engine/tools/web/page_reader.py): a page asked a question is read by a separate small model,
    so the chat model's prompt cache stays as it is; pages fetched again soon come from memory.
    """
    page_reader_model: str = "auto"          # auto = the smallest installed tool-capable model smaller than the chat's
                                             # (never one that would evict it); main = the chat's own model (before
                                             # RG-4); or a model name
    page_reader_cpu: bool = False            # a reader that does not fit beside the chat's model on the GPU reads on
                                             # the CPU (num_gpu 0, a shorter page excerpt); false = the chat's model reads
    save_binary: bool = False                # a fetched URL that is not a text page (an archive, an image, a scanned
                                             # PDF) is saved to the chat's files (100 MB at most); false = refused, as before
    page_cache_minutes: float = 15           # a page fetched again within this time is read from memory, unless the
                                             # server forbids it or allows less (Cache-Control); 0 = never


@dataclass
class VirtualContextSettings:
    """
    Virtual context (engine/agents/virtual_context): what leaves the context window of a chat is archived (masked
    tool outputs, trimmed messages, dropped notes, older copies of files) and comes back on demand (recall_context)
    or automatically when the latest content refers to it.
    """
    enabled: bool = True
    auto_recall: bool = True                 # recall at step boundaries (appended as a step note)
    auto_recall_share: float = 0.10          # room of one automatic recall, share of the history budget
    auto_recall_cooldown_steps: int = 8      # the same chunk is not recalled again within this many steps
    auto_recall_max_chunks: int = 3          # chunks per automatic recall
    auto_recall_max_per_turn: int = 6        # automatic recall notes per turn at most
    recall_max_tokens: int = 2000            # default size limit of a recall_context result
    file_working_set: bool = True            # a file read again: older copies in the window become handles
    embeddings: bool = True                  # hybrid search (BM25 alone when the embedding model would evict)
    embed_batch: int = 16
    index_max_lines: int = 10                # lines of the session index (older blocks are merged)
    situation_model: bool = False            # opt-in (R15.1, engine/agents/virtual_context/situation.py): the situation model of a personal chat by rules - key facts, goals, promises and open questions kept outside the lossy summary; no model call; false = as before
