"""
The live inference metrics in the Prometheus text format, under vLLM's metric names (so the dashboards and alerts
written for a vLLM server read CarlEgid unchanged) and CarlEgid's own facts under `carlegid:` names. Appended by
GET /metrics (engine/api/routes/system/metrics.py, telemetry.prometheus) after the turn metrics, whose names stay.

vLLM's names, labelled engine and model_name (the model a call asked for; engine: ollama, llama-server, colibri,
vllm, an endpoint's name):
  vllm:num_requests_running / vllm:num_requests_waiting           gauges (waiting: turns held for a turn slot, by
                                                                  their model; /v1 requests held for the GPU: "")
  vllm:kv_cache_usage_perc                                        llama-server's slots, vLLM's own, Strata's context
  vllm:prompt_tokens_total / vllm:generation_tokens_total         counters
  vllm:request_success_total{finished_reason="stop"|"abort"}       the calls that ended well / were stopped
  vllm:prefix_cache_queries_total / vllm:prefix_cache_hits_total  prompt tokens looked up / found in the prompt cache
  vllm:spec_decode_num_draft_tokens_total / ..._accepted_tokens_total
  vllm:time_to_first_token_seconds, vllm:inter_token_latency_seconds, vllm:e2e_request_latency_seconds,
  vllm:request_queue_time_seconds, vllm:request_prefill_time_seconds, vllm:request_decode_time_seconds   histograms
CarlEgid's own: carlegid:request_failure_total, carlegid:prompt_cached_tokens_total, carlegid:model_load_seconds,
carlegid:live_tokens_per_second, the GPUs (utilisation, memory, temperature, power, clocks), CPU and RAM, CarlEgid's
processes, the MoE placement and a Strata server's expert cache. A value that is not known is not written.
"""

from __future__ import annotations

from typing import Any, Iterable

from engine.core.telemetry.prometheus import escape_help, labels, number
from engine.llm.speeds.inference_metrics import InferenceMetrics

MB = 1024 * 1024
HISTOGRAM_NAMES = (("vllm:time_to_first_token_seconds", "ttft", "Time to the first token (the first streamed piece)."),
                   ("vllm:inter_token_latency_seconds", "itl", "Time between two streamed tokens."),
                   ("vllm:e2e_request_latency_seconds", "e2e", "A model call from its start to its end."),
                   ("vllm:request_queue_time_seconds", "queue",
                    "Time waiting for the GPU before the engine was asked."),
                   ("vllm:request_prefill_time_seconds", "prefill", "The engine's prompt-reading time."),
                   ("vllm:request_decode_time_seconds", "decode", "The engine's writing time."),
                   ("carlegid:model_load_seconds", "load", "Model loads a call waited for."))
COUNTER_NAMES = (("vllm:prompt_tokens_total", "prompt_tokens", "Prompt tokens of the finished calls."),
                 ("vllm:generation_tokens_total", "generated", "Generated tokens."),
                 ("vllm:prefix_cache_queries_total", "queried_tokens",
                  "Prompt tokens looked up in the prompt cache (calls whose engine says what it held)."),
                 ("vllm:prefix_cache_hits_total", "cached_tokens", "Prompt tokens the prompt cache already held."),
                 ("vllm:spec_decode_num_draft_tokens_total", "drafted", "Speculative draft tokens proposed."),
                 ("vllm:spec_decode_num_accepted_tokens_total", "accepted", "Speculative draft tokens accepted."),
                 ("carlegid:request_failure_total", "errors", "Model calls that failed."),
                 ("carlegid:prompt_cached_tokens_total", "cached_tokens", "Prompt tokens reused from the cache."),
                 ("carlegid:prompt_fresh_tokens_total", "fresh_tokens", "Prompt tokens really read (timed)."))


class Families:
    """The text, one # HELP / # TYPE per family before its first sample."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self._typed: set[str] = set()

    def sample(self, name: str, kind: str, help_text: str, value: Any, pairs: Iterable[tuple[str, Any]] = (),
               suffix: str = "", extra: tuple[str, str] | None = None) -> None:
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return                                    # unknown: no sample
        if name not in self._typed:
            self._typed.add(name)
            self.lines.append(f"# HELP {name} {escape_help(help_text)}")
            self.lines.append(f"# TYPE {name} {kind}")
        self.lines.append(f"{name}{suffix}{labels(pairs, extra)} {number(value)}")

    def text(self) -> str:
        return "\n".join(self.lines) + "\n" if self.lines else ""


def render(store: InferenceMetrics, *, waiting: dict[str, int] | None = None, kv_usage: dict[str, float] | None = None,
           gpus: list[dict] | None = None, system: dict | None = None, moe: dict | None = None,
           strata: dict | None = None) -> str:
    """The vLLM-named and carlegid: families (see the module docstring)."""
    out = Families()
    running: dict[tuple[str, str], int] = {}
    for call in store.running.values():
        running[("", call.model)] = running.get(("", call.model), 0) + 1
    series = sorted(store.series.values(), key=lambda item: (item.engine, item.model))
    for item in series:
        running.setdefault(("", item.model), 0)
    for (_, model), count in sorted(running.items()):
        out.sample("vllm:num_requests_running", "gauge", "Model calls in progress.", count, [("model_name", model)])
    for model, count in sorted((waiting or {"": 0}).items()):
        out.sample("vllm:num_requests_waiting", "gauge", "Requests waiting for a turn slot or for the GPU.", count,
                   [("model_name", model)])
    for model, usage in sorted((kv_usage or {}).items()):
        out.sample("vllm:kv_cache_usage_perc", "gauge", "KV cache in use (1 = full).", usage, [("model_name", model)])
    for name, key, help_text in COUNTER_NAMES:          # a family's samples together (the text format's rule)
        for item in series:
            out.sample(name, "counter", help_text, item.totals[key], [("engine", item.engine),
                                                                      ("model_name", item.model)])
    for item in series:
        for reason, key in (("stop", "ok"), ("abort", "stopped")):
            out.sample("vllm:request_success_total", "counter", "Model calls that finished.", item.totals[key],
                       [("engine", item.engine), ("model_name", item.model), ("finished_reason", reason)])
    for name, key, help_text in HISTOGRAM_NAMES:
        for item in series:
            _histogram(out, name, help_text, item.histograms[key], [("engine", item.engine),
                                                                    ("model_name", item.model)])
    out.sample("carlegid:live_tokens_per_second", "gauge", "Tokens streamed per second over the last seconds.",
               store.live_rate() or 0.0)
    _machine(out, gpus, system)
    _moe(out, moe)
    _strata(out, strata)
    return out.text()


def _histogram(out: Families, name: str, help_text: str, histogram: Any, pairs: list) -> None:
    if not histogram.count and name.startswith("carlegid:"):
        return
    running = 0
    for bound, hits in zip(histogram.bounds, histogram.counts):
        running += hits
        out.sample(name, "histogram", help_text, running, pairs, "_bucket", ("le", number(float(bound))))
    out.sample(name, "histogram", help_text, histogram.count, pairs, "_bucket", ("le", "+Inf"))
    out.sample(name, "histogram", help_text, round(histogram.total, 6), pairs, "_sum")
    out.sample(name, "histogram", help_text, histogram.count, pairs, "_count")


def _bytes(megabytes: Any) -> float | None:
    return megabytes * MB if isinstance(megabytes, (int, float)) else None


GPU_GAUGES = (("carlegid:gpu_utilization_percent", lambda gpu: gpu.get("utilization_pct"), "GPU busy, percent."),
              ("carlegid:gpu_memory_used_bytes", lambda gpu: _bytes(gpu.get("memory_used_mb")), "GPU memory in use."),
              ("carlegid:gpu_memory_total_bytes", lambda gpu: _bytes(gpu.get("memory_total_mb")), "GPU memory."),
              ("carlegid:gpu_temperature_celsius", lambda gpu: gpu.get("temperature_c"), "GPU temperature."),
              ("carlegid:gpu_power_watts", lambda gpu: gpu.get("power_w"), "GPU power draw."),
              ("carlegid:gpu_clock_sm_mhz", lambda gpu: gpu.get("clock_sm_mhz"), "GPU core clock."),
              ("carlegid:gpu_clock_memory_mhz", lambda gpu: gpu.get("clock_mem_mhz"), "GPU memory clock."))


def _machine(out: Families, gpus: list[dict] | None, system: dict | None) -> None:
    for name, read, help_text in GPU_GAUGES:            # one family's samples together, every GPU in it
        for gpu in gpus or []:
            out.sample(name, "gauge", help_text, read(gpu), [("gpu", gpu.get("index", "")),
                                                             ("name", gpu.get("name", ""))])
    machine = (system or {}).get("machine") or {}
    processes = (system or {}).get("processes") or {}
    ram_used, ram_total, rss = machine.get("ram_used_mb"), machine.get("ram_total_mb"), processes.get("rss_mb")
    out.sample("carlegid:cpu_percent", "gauge", "The computer's CPU busy, percent.", machine.get("cpu_pct"))
    out.sample("carlegid:ram_used_bytes", "gauge", "The computer's RAM in use.", _bytes(ram_used))
    out.sample("carlegid:ram_total_bytes", "gauge", "The computer's RAM.", _bytes(ram_total))
    out.sample("carlegid:process_resident_bytes", "gauge", "RAM of CarlEgid and the processes it started.",
               _bytes(rss))
    out.sample("carlegid:process_cpu_percent", "gauge", "CPU of CarlEgid and the processes it started.",
               processes.get("cpu_pct"))


def _moe(out: Families, moe: dict | None) -> None:
    if not moe:
        return
    pairs = [("model_name", moe.get("model", ""))]
    out.sample("carlegid:moe_gpu_layers", "gauge", "Layers whose routed experts are on the GPU.", moe["gpu_layers"],
               pairs)
    out.sample("carlegid:moe_ram_layers", "gauge", "Layers whose routed experts are in RAM.", moe["ram_layers"], pairs)


def _strata(out: Families, strata: dict | None) -> None:
    if not strata or not strata.get("reachable"):
        return
    pairs = [("model_name", strata.get("model") or "")]
    for name, key, help_text in (
            ("carlegid:strata_live_tokens_per_second", "live_tokens_per_second", "Strata's decode rate now."),
            ("carlegid:strata_expert_hit_rate", "hit_rate", "Share of the routed experts Strata found in VRAM."),
            ("carlegid:strata_pcie_share", "pcie_share", "Share of the routed experts Strata read over PCIe."),
            ("carlegid:strata_ram_blobs", "ram_blobs", "Expert blobs Strata read from RAM (last request)."),
            ("carlegid:strata_file_blobs", "file_blobs", "Expert blobs Strata read from the file (last request).")):
        out.sample(name, "gauge", help_text, strata.get(key), pairs)


__all__ = ["render"]
