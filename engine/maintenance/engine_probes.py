"""
What the inference servers CarlEgid runs say about themselves, for the live metrics page (live_metrics.py): read only,
cached, and never waited for at every refresh.

  llama_server(services, probes)   CarlEgid's llama-server while it runs: GET /slots (each slot's n_ctx and the
                                   tokens its KV cache holds, n_prompt_tokens; llama-server leaves the prompt text out
                                   unless LLAMA_SERVER_SLOTS_DEBUG is set, and every text field is dropped here anyway)
                                   and GET /metrics (llama.cpp's counters: started with --metrics, server_args.py)
  vllm(services, probes)           a vLLM server on this computer (remote_models.vllm on): its /metrics (requests
                                   running / waiting, KV cache use, prefix cache, speculative decoding)
  strata(services, probes)         a Strata server (strata_metrics.py; strata_base_url is the one hook)
  moe(services)                    the running llama-server's MoE placement: which layers' experts are on the GPU
                                   and which in RAM (engine/llm/backends/llamacpp/moe_placement.py), from memory

ProbeCache: one reading per address at most every PROBE_EVERY_S. A fresh one is answered from the cache; a stale one
is answered at once while one refresh runs in the background; only the very first reading of an address is waited
for, at most its timeout (TIMEOUT_S). A server that does not answer is None ("unknown" on the page).
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import TYPE_CHECKING, Any, Awaitable, Callable

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

PROBE_EVERY_S = 3.0
TIMEOUT_S = 0.8
FORGET_S = 120.0                     # an address not asked for this long leaves the cache
MAX_BYTES = 512 * 1024
MB = 1024 * 1024
SAMPLE = re.compile(r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{[^}]*\})?\s+(\S+)")
LLAMA_NAMES = ("prompt_tokens_total", "prompt_tokens_cached_total", "prompt_seconds_total", "tokens_predicted_total",
               "tokens_predicted_seconds_total", "n_decode_total", "n_tokens_max", "spec_decode_num_draft_tokens_total",
               "spec_decode_num_accepted_tokens_total", "spec_decode_num_drafts_total", "prompt_tokens_seconds",
               "predicted_tokens_seconds", "requests_processing", "requests_deferred", "n_busy_slots_per_decode",
               "kv_cache_usage_ratio", "kv_cache_tokens")
VLLM_NAMES = {"vllm:num_requests_running": "running", "vllm:num_requests_waiting": "waiting",
              "vllm:kv_cache_usage_perc": "kv_cache_usage", "vllm:gpu_cache_usage_perc": "kv_cache_usage",
              "vllm:prefix_cache_queries_total": "prefix_queries", "vllm:prefix_cache_hits_total": "prefix_hits",
              "vllm:gpu_prefix_cache_queries_total": "prefix_queries",
              "vllm:gpu_prefix_cache_hits_total": "prefix_hits",
              "vllm:spec_decode_num_draft_tokens_total": "drafted",
              "vllm:spec_decode_num_accepted_tokens_total": "accepted",
              "vllm:prompt_tokens_total": "prompt_tokens", "vllm:generation_tokens_total": "generated",
              "vllm:request_success_total": "succeeded"}


class ProbeCache:
    """The readings of the servers (one per engine application: app.state.engine_probes)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._entries: dict[str, dict[str, Any]] = {}

    async def get(self, key: str, reader: Callable[[], Awaitable[Any]]) -> Any:
        now = self._clock()
        for old in [name for name, entry in self._entries.items() if now - entry["asked"] > FORGET_S]:
            self._entries.pop(old, None)
        entry = self._entries.setdefault(key, {"at": None, "value": None, "task": None, "asked": now})
        entry["asked"] = now
        if entry["at"] is not None and now - entry["at"] < PROBE_EVERY_S:
            return entry["value"]
        if entry["task"] is None:
            entry["task"] = asyncio.ensure_future(self._refresh(entry, reader))
        if entry["at"] is None:                       # the first reading of this address: waited for, briefly
            try:
                await asyncio.wait_for(asyncio.shield(entry["task"]), TIMEOUT_S + 0.2)
            except asyncio.TimeoutError:
                return None
        return entry["value"]

    async def _refresh(self, entry: dict[str, Any], reader: Callable[[], Awaitable[Any]]) -> None:
        try:
            entry["value"] = await reader()
        except Exception as exc:                      # a probe never fails the page: unknown
            logger.debug("Metrics probe failed: %r", exc)
            entry["value"] = None
        finally:
            entry["at"], entry["task"] = self._clock(), None


def shared_probes(state: Any) -> ProbeCache:
    """The application's one probe cache (app.state.engine_probes): the page and GET /metrics share its readings."""
    probes = getattr(state, "engine_probes", None)
    if probes is None:
        probes = state.engine_probes = ProbeCache()
    return probes


async def _get(url: str) -> tuple[int, str] | None:
    import httpx

    from engine.core.platform.http_client import make_client

    timeout = httpx.Timeout(TIMEOUT_S, connect=0.3)
    try:
        async with make_client("local", timeout=timeout, verify=False) as client:   # loopback HTTP: no TLS context
            response = await client.get(url)
    except httpx.HTTPError:
        return None
    if len(response.content) > MAX_BYTES:
        return None
    return response.status_code, response.text


def prometheus_values(text: str, wanted: Callable[[str], str | None]) -> dict[str, float]:
    """name -> value (summed over its label sets) of the Prometheus text lines whose name `wanted` keeps."""
    values: dict[str, float] = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        found = SAMPLE.match(line)
        key = wanted(found.group(1)) if found else None
        if key is None:
            continue
        try:
            values[key] = values.get(key, 0.0) + float(found.group(3))
        except ValueError:
            continue
    return values


# --------------------------------------------------------------------------- #
# llama-server
# --------------------------------------------------------------------------- #

def _server(services: "ModelAccess") -> Any:
    server = getattr(getattr(services, "llamacpp", None), "_server", None)
    return server if server is not None and getattr(server, "alive", False) else None


def parse_slots(slots: Any) -> list[dict[str, Any]] | None:
    """Each slot's id, context and the tokens its KV cache holds (never a text field)."""
    if not isinstance(slots, list):
        return None
    rows = []
    for slot in slots:
        if not isinstance(slot, dict):
            continue
        n_ctx = slot.get("n_ctx") if isinstance(slot.get("n_ctx"), int) else None
        held = slot.get("n_prompt_tokens")
        held = held if isinstance(held, int) else slot.get("n_past") if isinstance(slot.get("n_past"), int) else None
        rows.append({"id": slot.get("id"), "n_ctx": n_ctx, "tokens": held,
                     "processing": bool(slot.get("is_processing")), "speculative": slot.get("speculative"),
                     "cached": slot.get("n_prompt_tokens_cache") if isinstance(slot.get("n_prompt_tokens_cache"),
                                                                                int) else None,
                     "fill": round(held / n_ctx, 4) if held is not None and n_ctx else None})
    return rows


async def _read_llama(base_url: str) -> dict[str, Any]:
    import json

    slots_answer, metrics_answer = await asyncio.gather(_get(f"{base_url}/slots"), _get(f"{base_url}/metrics"))
    slots = None
    if slots_answer and slots_answer[0] == 200:
        try:
            slots = parse_slots(json.loads(slots_answer[1]))
        except ValueError:
            slots = None
    counters = None
    if metrics_answer and metrics_answer[0] == 200:   # 501 without --metrics: unknown
        counters = prometheus_values(metrics_answer[1], lambda name: name[9:] if name.startswith("llamacpp:")
                                     and name[9:] in LLAMA_NAMES else None)
    held = [slot for slot in slots or [] if slot["tokens"] is not None and slot["n_ctx"]]
    usage = round(sum(s["tokens"] for s in held) / sum(s["n_ctx"] for s in held), 4) if held else None
    if usage is None and counters and "kv_cache_usage_ratio" in counters:
        usage = round(counters["kv_cache_usage_ratio"], 4)
    return {"slots": slots, "metrics": counters, "kv_cache_usage": usage}


async def llama_server(services: "ModelAccess", probes: ProbeCache) -> dict[str, Any] | None:
    server = _server(services)
    if server is None:
        return None
    base_url = str(getattr(server, "base_url", "") or "")
    reading = await probes.get(f"llama:{base_url}", lambda: _read_llama(base_url)) if base_url else None
    return {"model": str(getattr(server, "model", "") or ""), "context": getattr(server, "context", None),
            "speculation": getattr(server, "speculation", None), "pid": getattr(server, "pid", None),
            **(reading or {"slots": None, "metrics": None, "kv_cache_usage": None})}


# --------------------------------------------------------------------------- #
# vLLM, Strata
# --------------------------------------------------------------------------- #

def _setting(section: Any, key: str, default: Any = None) -> Any:
    return section.get(key, default) if isinstance(section, dict) else getattr(section, key, default)


async def _read_vllm(base_url: str) -> dict[str, Any] | None:
    answer = await _get(f"{base_url}/metrics")
    if not answer or answer[0] != 200:
        return None
    values = prometheus_values(answer[1], VLLM_NAMES.get)
    queries, hits = values.get("prefix_queries"), values.get("prefix_hits")
    drafted, accepted = values.get("drafted"), values.get("accepted")
    return {**values, "prefix_hit_rate": round(hits / queries, 4) if queries and hits is not None else None,
            "acceptance": round(accepted / drafted, 4) if drafted and accepted is not None else None}


async def vllm(services: "ModelAccess", probes: ProbeCache) -> dict[str, Any] | None:
    section = getattr(getattr(services.settings, "remote_models", None), "vllm", None)
    if section is None or not _setting(section, "enabled", False):
        return None
    url = str(_setting(section, "url", "") or "").strip().rstrip("/")
    base_url = url[:-3] if url.endswith("/v1") else url
    if not base_url:
        return None
    reading = await probes.get(f"vllm:{base_url}", lambda: _read_vllm(base_url))
    return {"url": base_url, "model": str(_setting(section, "model_id", "") or ""), "metrics": reading}


async def strata(services: "ModelAccess", probes: ProbeCache) -> dict[str, Any] | None:
    from engine.maintenance import strata_metrics

    base_url = strata_metrics.strata_base_url(services.settings)
    if not base_url:
        return None
    reading = await probes.get(f"strata:{base_url}", lambda: strata_metrics.read(base_url))
    return {"url": base_url, "reachable": reading is not None, **(reading or {})}


# --------------------------------------------------------------------------- #
# MoE placement
# --------------------------------------------------------------------------- #

def moe(services: "ModelAccess") -> dict[str, Any] | None:
    """Per layer of the running llama-server's model: its routed experts on the GPU or in RAM, their size, how many
    times the layer runs per token (a looped model). None: no server, a dense model, or a profile not read yet."""
    server = _server(services)
    profiles = getattr(getattr(services, "llamacpp", None), "_profiles", None)
    profile = profiles.get(server.model) if server is not None and isinstance(profiles, dict) else None
    if profile is None or not getattr(profile, "is_moe", False) or not profile.expert_bytes:
        return None
    from engine.llm.backends.llamacpp.moe_placement import cpu_expert_layers, runs_of

    in_ram = set(cpu_expert_layers(profile, int(getattr(server, "cpu_moe_layers", 0) or 0)))
    layers = [{"layer": index, "where": "ram" if index in in_ram else "gpu", "expert_mb": round(size / MB, 1),
               "runs": runs_of(profile, index)} for index, size in enumerate(profile.expert_bytes)]
    on_gpu = [row for row in layers if row["where"] == "gpu"]
    return {"model": str(server.model), "experts": int(getattr(profile, "expert_count", 0) or 0) or None,
            "layers": layers, "gpu_layers": len(on_gpu), "ram_layers": len(in_ram),
            "gpu_expert_mb": round(sum(row["expert_mb"] for row in on_gpu), 1),
            "ram_expert_mb": round(sum(row["expert_mb"] for row in layers if row["where"] == "ram"), 1)}


__all__ = ["ProbeCache", "llama_server", "moe", "parse_slots", "prometheus_values", "shared_probes", "strata",
           "vllm"]
