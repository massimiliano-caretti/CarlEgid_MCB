"""
A Strata server's own metrics (github.com/Niko1221/Strata, a local inference engine for large Mixture-of-Experts
models; docs/research/2026-12-09-strata-compared.md) for the live metrics page and GET /metrics: read only, from its
GET /metrics JSON, the same record its Monitor tab shows. Isolated on purpose: nothing here starts, stops or
configures Strata, and only strata_base_url() knows where the address comes from.

  strata_base_url(settings)   THE hook: the address of the Strata server CarlEgid uses, None when there is none
                              (remote_models.strata, enabled, its url; the engine selector's settings plug in here)
  read(base_url, ...)         GET <base>/metrics as JSON (Accept: application/json; Strata answers Prometheus text
                              only to a text/plain Accept), None when it does not answer in time
  normalise(raw)              its fields in CarlEgid's names; a field Strata does not send stays None

Strata's record (serve/server.py metrics(), serve/prometheus.py): engine {model, max_context, version,
drafter, drafting, drafting_note}, live {state, tok_s, tok_s_mean, prefill_tok_s_mean, prompt_tokens, generated,
reused, running, queued, waiting, slots[] {held_tokens}}, requests[] newest first {time, duration_s, finish,
prompt_tokens, reused, prompt_read, output_tokens, first_engine_token_s, prompt_ms, decode_ms, decode_tok_s, hit_rate
(the share of the routed experts found in VRAM), pcie_share (the share read over PCIe), ram_blobs, file_blobs, file_mb,
drafts_offered, drafts_accepted}, totals {requests, prompt_tokens, reused, output_tokens, prompt_ms, decode_ms,
drafts_offered, drafts_accepted}, hardware {gpu_util, gpu_mem_used, gpu_mem_total, gpu_temp, gpu_power,
gpu_power_limit, gpu_pcie_rx_mb, gpu_pcie_tx_mb, cpu, ram_used, ram_total, tok_s_mean, prefill_tok_s_mean},
conversation_cache {parked, parks, restores, evictions}. Checked against a real answer of strata-inkling 0.1.73, whose
expert fields are null for a model that fits the card. The flat Prometheus-style names (live_tok_s, gpu_util,
ram_used_bytes...) are read too, so a flatter or older answer still maps. The prompt-reading speed counts only the fresh
tokens (prompt_tokens minus reused) over prompt_ms: a request that read no new token has none.
"""

from __future__ import annotations

from typing import Any

DEFAULT_URL = "http://127.0.0.1:8797"
TIMEOUT_S = 0.8
MAX_BYTES = 2 * 1024 * 1024          # a /metrics answer larger than this is not read (its 500 kept requests stay out)
REQUESTS = 20                        # the newest requests kept from its list


def strata_base_url(settings: Any) -> str | None:
    """The Strata server's address (no /v1), or None. Reads remote_models.strata: a dict or an object with
    `enabled` and `url` ("http://127.0.0.1:8797/v1"); absent or off = None. The one place to wire the settings."""
    section = getattr(getattr(settings, "remote_models", None), "strata", None)
    if section is None:
        return None
    get = section.get if isinstance(section, dict) else (lambda key, default=None: getattr(section, key, default))
    if not get("enabled", False):
        return None
    url = str(get("url", "") or get("base_url", "") or DEFAULT_URL).strip().rstrip("/")
    return url[:-3] if url.endswith("/v1") else url


async def read(base_url: str = DEFAULT_URL, *, client: Any = None, timeout_s: float = TIMEOUT_S) -> dict | None:
    """Strata's /metrics JSON, normalised (None: unreachable, too slow, too large or not JSON)."""
    import httpx

    from engine.core.platform.http_client import make_client

    url = f"{base_url.rstrip('/')}/metrics"
    owned = client is None
    if owned:                                         # loopback HTTP only: no TLS context to build
        client = make_client("local", timeout=httpx.Timeout(timeout_s, connect=min(0.3, timeout_s)), verify=False)
    try:
        response = await client.get(url, headers={"Accept": "application/json"})
        if response.status_code != 200 or len(response.content) > MAX_BYTES:
            return None
        raw = response.json()
    except (httpx.HTTPError, ValueError):
        return None
    finally:
        if owned:
            await client.aclose()
    return normalise(raw) if isinstance(raw, dict) else None


# --------------------------------------------------------------------------- #
# The mapping
# --------------------------------------------------------------------------- #

def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _first(*values: Any) -> float | None:
    for value in values:
        found = _number(value)
        if found is not None:
            return found
    return None


def _ratio(part: float | None, whole: float | None) -> float | None:
    return round(part / whole, 4) if part is not None and whole else None


def _rate(tokens: float | None, ms: float | None) -> float | None:
    return round(tokens / (ms / 1000), 1) if tokens and ms and ms > 0 else None


def _request(row: dict) -> dict[str, Any]:
    prompt, reused = _number(row.get("prompt_tokens")), _number(row.get("reused"))
    read_tokens = _first(row.get("prompt_read"),
                         prompt - reused if prompt is not None and reused is not None else None)
    prompt_ms, decode_ms = _number(row.get("prompt_ms")), _number(row.get("decode_ms"))
    offered, accepted = _number(row.get("drafts_offered")), _number(row.get("drafts_accepted"))
    first = _number(row.get("first_engine_token_s"))
    return {"time": _number(row.get("time")), "finish": row.get("finish"),
            "prompt_tokens": prompt, "reused_tokens": reused, "fresh_tokens": read_tokens,
            "output_tokens": _number(row.get("output_tokens")), "prompt_ms": prompt_ms, "decode_ms": decode_ms,
            "ttft_ms": round(first * 1000, 1) if first is not None else None,
            "duration_ms": round(row["duration_s"] * 1000, 1) if _number(row.get("duration_s")) is not None else None,
            "prompt_tokens_per_s": _rate(read_tokens, prompt_ms),
            "tokens_per_s": _first(row.get("decode_tok_s")),
            "hit_rate": _number(row.get("hit_rate")), "pcie_share": _number(row.get("pcie_share")),
            "ram_blobs": _number(row.get("ram_blobs")), "file_blobs": _number(row.get("file_blobs")),
            "file_mb": _number(row.get("file_mb")),
            "drafts_offered": offered, "drafts_accepted": accepted, "acceptance": _ratio(accepted, offered)}


def normalise(raw: dict[str, Any]) -> dict[str, Any]:
    """Strata's /metrics in CarlEgid's names (see the module docstring); every unknown field None."""
    engine = raw.get("engine") if isinstance(raw.get("engine"), dict) else {}
    live = raw.get("live") if isinstance(raw.get("live"), dict) else {}
    totals = raw.get("totals") if isinstance(raw.get("totals"), dict) else {}
    hardware = raw.get("hardware") if isinstance(raw.get("hardware"), dict) else {}
    rows = [row for row in raw.get("requests") or [] if isinstance(row, dict)]
    requests = [_request(row) for row in rows[:REQUESTS]]
    last = requests[0] if requests else {}
    cache = raw.get("conversation_cache") if isinstance(raw.get("conversation_cache"), dict) else {}
    prompt, reused = _number(totals.get("prompt_tokens")), _number(totals.get("reused"))
    offered = _first(totals.get("drafts_offered"), raw.get("drafts_offered"), last.get("drafts_offered"))
    accepted = _first(totals.get("drafts_accepted"), raw.get("drafts_accepted"), last.get("drafts_accepted"))
    busy = live.get("state") in ("reading", "generating")
    max_context = _first(engine.get("max_context"))
    held = [_number(slot.get("held_tokens")) for slot in live.get("slots") or [] if isinstance(slot, dict)]
    held = [tokens for tokens in held if tokens is not None]          # idle: the fullest slot's tokens in the KV cache
    used = ((_number(live.get("prompt_tokens")) or 0) + (_number(live.get("generated")) or 0) if busy
            else max(held) if held else None)
    fresh = prompt - reused if prompt is not None and reused is not None else None
    return {
        "model": engine.get("model") or raw.get("model"),
        "version": engine.get("version"),
        "state": live.get("state") or raw.get("state"),
        "drafter": engine.get("drafter"), "drafting": engine.get("drafting"),
        "drafting_note": str(engine.get("drafting_note") or "")[:400] or None,
        "live_tokens_per_s": _first(live.get("tok_s"), raw.get("live_tok_s")),
        "mean_tokens_per_s": _first(live.get("tok_s_mean"), hardware.get("tok_s_mean")),
        "live_prompt_tokens_per_s": _first(live.get("prefill_tok_s_mean"), hardware.get("prefill_tok_s_mean"),
                                           raw.get("live_prefill_tok_s_mean")),
        "running": _first(live.get("running"), 1 if busy else 0 if live else None),
        "queued": _first(live.get("queued")),
        "waiting": _first(live.get("waiting")),
        "context": {"used": used, "max": max_context, "fill": _ratio(used, max_context) if used is not None else None,
                    "reused": _number(live.get("reused"))},
        # the experts: the last request's share found in VRAM, read over PCIe, and the blobs read from RAM / file
        "hit_rate": _first(last.get("hit_rate"), raw.get("hit_rate"), raw.get("last_hit_rate")),
        "pcie_share": _first(last.get("pcie_share"), raw.get("pcie_share")),
        "ram_blobs": _first(last.get("ram_blobs"), raw.get("ram_blobs")),
        "file_blobs": _first(last.get("file_blobs"), raw.get("file_blobs")),
        "file_mb": _first(last.get("file_mb"), raw.get("file_mb")),
        "drafts_offered": offered, "drafts_accepted": accepted, "acceptance": _ratio(accepted, offered),
        "conversation_cache": {key: _number(cache.get(key)) for key in ("parked", "parks", "restores", "evictions")},
        "gpu_util": _first(hardware.get("gpu_util"), raw.get("gpu_util")),
        "gpu_temp_c": _first(hardware.get("gpu_temp")), "gpu_power_w": _first(hardware.get("gpu_power")),
        "gpu_power_limit_w": _first(hardware.get("gpu_power_limit")), "cpu_percent": _first(hardware.get("cpu")),
        "pcie_rx_mb_s": _first(hardware.get("gpu_pcie_rx_mb")), "pcie_tx_mb_s": _first(hardware.get("gpu_pcie_tx_mb")),
        "gpu_mem_used_bytes": _first(hardware.get("gpu_mem_used"), raw.get("gpu_mem_used_bytes")),
        "gpu_mem_total_bytes": _first(hardware.get("gpu_mem_total"), raw.get("gpu_mem_total_bytes")),
        "ram_used_bytes": _first(hardware.get("ram_used"), raw.get("ram_used_bytes"), raw.get("ram_used")),
        "ram_total_bytes": _first(hardware.get("ram_total"), raw.get("ram_total_bytes")),
        "totals": {"requests": _number(totals.get("requests")), "prompt_tokens": prompt, "reused_tokens": reused,
                   "fresh_tokens": fresh, "output_tokens": _number(totals.get("output_tokens")),
                   "prompt_ms": _number(totals.get("prompt_ms")), "decode_ms": _number(totals.get("decode_ms")),
                   "cache_hit_rate": _ratio(reused, prompt),
                   "prompt_tokens_per_s": _rate(fresh, _number(totals.get("prompt_ms"))),
                   "tokens_per_s": _rate(_number(totals.get("output_tokens")), _number(totals.get("decode_ms")))},
        "requests": requests,
    }


__all__ = ["DEFAULT_URL", "normalise", "read", "strata_base_url"]
