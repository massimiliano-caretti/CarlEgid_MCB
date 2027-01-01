"""Settings of the performance section (config/settings.yaml performance:)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class PerformanceSettings:
    """Speed of the local models (engine/llm/context/turn_context_pin.py, slow_mode.py, prefill_cache.py, route_cost.py)."""
    # num_ctx of a model never changes inside a turn: a later plan may only keep or grow it (a different num_ctx makes
    # Ollama reload the model and re-read the whole prompt). false = every call is planned on its own (as before)
    pin_context_per_turn: bool = True
    # A chat's history grows the context before it is compacted: every window budget is the
    # model's recommended maximum (ollama.context_caps by size, never above the model's own), and a step whose prompt
    # does not fit the loaded context grows it up to there. false = the history is compacted inside the loaded context
    grow_before_compaction: bool = True
    # The loaded context grows only when prompt + tools + the whole expected reply would not fit it, and then to the size
    # with the working room (engine/agents/loop/context_growth.py; night trial 2026-12-20: 4 reloads of 17.6-23.1 s
    # each, at 18,945 real prompt tokens of 32,768). false = as before: grows as soon as the working room does not fit
    grow_when_needed: bool = True
    # The prompt a turn sends fits the context the memory allows its model on this machine (MemoryAllowanceMixin of
    # engine/llm/context/context_hold.py): the history is compacted to it, the hold and the
    # plan's headroom stop at it, so a model never starts with a bigger context that spills to RAM. false = as before
    prompt_within_memory: bool = True
    # One context per loaded model (engine/llm/context/context_hold.py): every call to a model
    # uses the context it is loaded with (background jobs included) and a fresh load starts at the largest need of its
    # recent turns; it grows when a turn needs more and never shrinks while loaded. false = decided per call (as before)
    one_context_per_model: bool = True
    # Tools a chat's sticky list adds to its base set before it starts again (a changed list re-reads the whole chat;
    # TODO.md item 5 measures the value: more tools keep more prefixes but offer more definitions to a small model)
    sticky_extra_tools: int = 14
    # The warm-up loads the default model at the 90th percentile of the context its past turns needed (learned here,
    # data/context_needs.json) instead of a typical first prompt. false = the typical first prompt (as before)
    warm_up_learned_context: bool = True
    # Slow mode: a call writing below this share of the model's own 90th-percentile speed (measured on this machine)
    # is logged, shown in a short note and makes the memory planner plan the GPU again once at the next turn. 0 = off
    slow_mode_ratio: float = 0.4
    # The chat comes first on the GPU (engine/llm/residency/chat_priority.py): at the start of a turn an idle llama-server of
    # another model is stopped, and a chat model left split between GPU and CPU is reloaded when the GPU now has room
    # for all of it. false = as before
    chat_gpu_priority: bool = True
    # Prompt-reading speed measured only on the part of the prompt Ollama did not have in its cache (a cache hit no
    # longer inflates it). false = the whole prompt divided by the reading time (as before)
    cold_prefill_stats: bool = True
    # Router: a "multi-step" request stays on the model already loaded when switching would cost more than it gains
    # (measured success per model, predicted cost from the measured speeds). false = keywords only (as before)
    cost_aware_routing: bool = True
    route_min_success_gain: float = 0.10     # success-rate gain of the other model that is worth a switch
    route_max_cost_ratio: float = 4.0        # a switch to a model this many times slower per turn needs twice the gain
    # Escalation to a bigger model only when its predicted cost (load, first read, remaining steps) fits the time left
    # in the turn's budget. false = whenever the bigger model fits in memory (as before)
    cost_aware_escalation: bool = True
    # Embedding model: auto = on the CPU while the VRAM is tight (a chat model split between GPU and CPU, or the
    # embedding model would not fit beside the loaded models) | gpu = as before | cpu = always on the CPU
    embedding_device: str = "auto"
    # Processor threads of the embedding model when Ollama runs it there: 0 = auto (half the logical ones, 8 at most) |
    # N | -1 = Ollama decides (as before: every physical core; with other programs at work each step then waits for the
    # slowest thread, and a short request took 2-3 s instead of 0.1 s, measured 2026-12-31)
    embedding_threads: int = 0
    # Measuring the engine itself (engine/core/perf, GET /api/diagnostics/performance; never changes a prompt):
    # durations of the chat-turn phases, and the event-loop stall monitor (a stall longer than this is logged once
    # with the blocking stack). false / 0 = off
    phase_timings: bool = True
    loop_lag_ms: int = 200
    # At the end of the start-up the heap is frozen (gc.freeze): full collections stop walking the start-up's objects
    gc_freeze: bool = True
    # PERF-14 (engine/core/perf/loop_lag.py IdleHeap): with the start-up frozen, a full collection runs once CarlEgid
    # has been idle 1 s after the last chat turn (never inside one): the turns' cyclic garbage is freed while nobody
    # waits, not by a 20-80 ms full collection in the middle of a later turn. false = as before
    gc_idle_collect: bool = True
    # The first chat turn after a start as fast as the next ones: what it would load the first time (the turn's
    # modules, the interface catalogs, the domain agents' manifests) is loaded at start-up in a thread
    # (engine/app/turn_warm_up.py). false = loaded by the first turn, on the event loop (as before)
    warm_turn_path: bool = True


@dataclass
class TelemetrySettings:
    """
    OpenTelemetry export of the chat turns (engine/core/telemetry, OFF by default): one trace per turn (the turn, its
    model calls, their tool calls: durations, model, token counts, tool name and outcome; no message text) and the
    turn metrics, sent over OTLP/HTTP to `otlp_endpoint`. Needs the optional opentelemetry-sdk package: without it
    the doctor says "not installed" and nothing runs. The headers (an API key of the collector) come from the
    secret store: the environment variable `headers_env_var` or data/secrets/otlp_headers ("name=value,name=value").
    """
    enabled: bool = False
    otlp_endpoint: str = ""             # e.g. http://127.0.0.1:4318 (/v1/traces and /v1/metrics are appended)
    service_name: str = "carlegid"
    # Tool spans also carry the call's arguments, secrets masked, the home folder as "~", cut to a few hundred
    # characters; never in a chat marked confidential (engine/security/privacy/sensitive.py)
    include_arguments: bool = False
    timeout_s: float = 10
    headers_env_var: str = "CARLEGID_OTLP_HEADERS"
    # GET /metrics on the engine port: the same metrics in the Prometheus text format (0.0.4), plus a few gauges read
    # from memory (turns running and waiting, GPU queue). Owner only: this computer, or an admin account from the
    # network (its session token); the scrape reads memory only. Independent of `enabled`: on its own nothing leaves
    # the computer unless a scraper asks. false = 404
    prometheus: bool = False
