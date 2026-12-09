"""
The live metrics page's one answer (engine/maintenance/live_metrics.py) and its Prometheus export
(engine/maintenance/metrics_export.py), with fakes (no GPU, no server):

- the answer carries the monitor, every model call's metrics, the waiting calls (turn slots and the GPU), the
  servers, the MoE placement, the drafters saved across restarts and the API monitor's state (never a body); a part
  that raises is None and the rest answers; its own cost is measured;
- the export: strict text format 0.0.4 (one family's samples together, cumulative buckets ending at +Inf), vLLM's
  names with engine and model_name, CarlEgid's own under carlegid:, an unknown value never written.
"""

from __future__ import annotations

import asyncio
import json
import re
from types import SimpleNamespace

import pytest

from engine.llm.speeds import inference_metrics
from engine.maintenance import engine_probes, live_metrics, metrics_export
from tests.unit.api.routes.system.test_metrics_route import parse
from tests.unit.maintenance.test_live_monitor import FakeSampler, runner, services

GPUS = [{"index": "0", "name": "RTX", "memory_used_mb": 7420, "memory_total_mb": 8192, "utilization_pct": 93,
         "temperature_c": 78, "power_w": 81.2, "power_limit_w": None, "clock_sm_mhz": 1605, "clock_mem_mhz": 6001,
         "clock_sm_max_mhz": 2100}]
SYSTEM = {"machine": {"cpu_pct": 23.4, "ram_total_mb": 62977, "ram_used_mb": 30112},
          "processes": {"count": 6, "rss_mb": 5210, "cpu_pct": 41.0, "top": []}, "uptime_s": 54.0}
FINAL = {"prompt_eval_count": 2000, "eval_count": 10, "prompt_eval_duration": 400_000_000,
         "eval_duration": 250_000_000, "prompt_cached_tokens": 1800, "prompt_new_tokens": 200, "speculation": "mtp",
         "draft_tokens": 8, "draft_accepted_tokens": 6}


@pytest.fixture
def store():
    fresh = inference_metrics.reset()
    for engine in ("llama-server", "ollama"):
        call = fresh.begin("qwen3:8b", "chat", True, 8192)
        call.piece()
        call.piece()
        call.final = FINAL
        call.end(engine)
    yield fresh
    inference_metrics.reset()


def take(svc, sampler=None, **kwargs):
    return asyncio.run(live_metrics.snapshot(svc, runner(running=[{"conversation": "c1", "model": "qwen3:8b",
                                                                    "waiting_slot": True}]),
                                             sampler or FakeSampler(GPUS, SYSTEM), engine_probes.ProbeCache(),
                                             **kwargs))


def test_the_answer_carries_every_part_and_no_body(store):
    view = take(services(), requests=1, api_log=SimpleNamespace(enabled=True, total=12), gpu_waiters=2)
    assert set(view) == {"version", "time", "monitor", "inference", "servers", "moe", "saved", "api_monitor",
                         "cost_ms"}
    assert view["monitor"]["gpu"]["devices"][0]["clock_sm_mhz"] == 1605
    inference = view["inference"]
    assert inference["totals"]["requests"] == 2 and len(inference["records"]) == 1
    assert set(inference["engines"]) == {"llama-server", "ollama"} and inference["drafters"][0]["drafter"] == "mtp"
    assert inference["waiting"]["gpu_admission"] == 2 and inference["waiting"]["total"] >= 2
    assert view["servers"] == {"llama_server": {"model": "Qwen3-4B-Q4.gguf", "context": 16384, "speculation": None,
                                                "pid": 4242, "slots": None, "metrics": None,
                                                "kv_cache_usage": None},
                               "vllm": None, "strata": None}
    assert view["api_monitor"] == {"enabled": True, "total": 12, "keeps_bodies": False}
    assert view["moe"] is None and view["saved"] is None and view["cost_ms"] >= 0
    json.dumps(view)                                          # the route's answer as it is


def test_a_part_that_raises_is_unknown_and_the_rest_answers(store, monkeypatch):
    async def broken(services, probes):
        raise RuntimeError("probe broke")

    monkeypatch.setattr(engine_probes, "llama_server", broken)
    monkeypatch.setattr(engine_probes, "moe", lambda services: 1 / 0)
    view = take(services(), sampler=FakeSampler(fail_gpus=True))
    assert view["servers"]["llama_server"] is None and view["moe"] is None
    assert view["inference"]["totals"]["requests"] == 2 and view["monitor"]["gpu"]["devices"] is None
    assert view["api_monitor"] == {"enabled": False, "total": 0, "keeps_bodies": False}


def test_the_saved_drafters_come_from_the_speculation_file(store, tmp_path, monkeypatch):
    from engine.llm.speeds import speculation

    saved = {"qwen3:8b|x": {"code/mtp": {"requests": 3, "acceptance": 0.7}}}
    monkeypatch.setattr(speculation, "stats_at", lambda data_dir: SimpleNamespace(summary=lambda: saved))
    svc = services(settings=SimpleNamespace(paths=SimpleNamespace(data_dir=str(tmp_path)),
                                            server=SimpleNamespace(max_parallel_turns=2)))
    assert take(svc)["saved"] is None                         # nothing saved yet
    (tmp_path / speculation.FILE_NAME).write_text("{}", encoding="utf-8")
    rows = take(svc)["saved"]
    assert rows == [{"model": "qwen3:8b", "kind": "code", "drafter": "mtp", "requests": 3, "acceptance": 0.7}]


# --------------------------------------------------------------------------- #
# The Prometheus export
# --------------------------------------------------------------------------- #

def export(store, **parts):
    return metrics_export.render(store, **parts)


def test_the_export_is_strict_text_with_vllm_and_carlegid_names(store):
    moe = {"model": "Q", "gpu_layers": 30, "ram_layers": 18}
    strata = {"reachable": True, "model": "Inkling", "live_tokens_per_second": None, "hit_rate": 0.8,
              "pcie_share": None, "ram_blobs": 4, "file_blobs": 0}
    two = GPUS + [{**GPUS[0], "index": "1", "temperature_c": None}]
    text = export(store, waiting={"": 1, "qwen3:8b": 2}, kv_usage={"Q": 0.25}, gpus=two, system=SYSTEM, moe=moe,
                  strata=strata)
    types, helps, samples = parse(text)
    declared = None
    for line in text.splitlines():                                       # every family's samples together
        if line.startswith("# TYPE "):
            declared = line.split(" ")[2]
        elif not line.startswith("#"):
            name = line.split("{")[0].split(" ")[0]
            assert declared in (name, re.sub(r"_(bucket|sum|count)$", "", name)), line
    for name in ("vllm:num_requests_running", "vllm:num_requests_waiting", "vllm:kv_cache_usage_perc",
                 "carlegid:live_tokens_per_second", "carlegid:gpu_utilization_percent", "carlegid:moe_gpu_layers"):
        assert types[name] == "gauge", name
    for name in ("vllm:prompt_tokens_total", "vllm:generation_tokens_total", "vllm:request_success_total",
                 "vllm:prefix_cache_queries_total", "vllm:prefix_cache_hits_total",
                 "vllm:spec_decode_num_draft_tokens_total", "vllm:spec_decode_num_accepted_tokens_total",
                 "carlegid:request_failure_total", "carlegid:prompt_fresh_tokens_total"):
        assert types[name] == "counter", name
    for name in ("vllm:time_to_first_token_seconds", "vllm:inter_token_latency_seconds",
                 "vllm:e2e_request_latency_seconds", "vllm:request_queue_time_seconds",
                 "vllm:request_prefill_time_seconds", "vllm:request_decode_time_seconds"):
        assert types[name] == "histogram", name
    assert "carlegid:model_load_seconds" not in types                    # no load measured: no family
    values = {(name, tuple(sorted(labels.items()))): value for name, labels, value in samples}
    series = (("engine", "llama-server"), ("model_name", "qwen3:8b"))
    assert values[("vllm:prefix_cache_hits_total", series)] == "1800"
    assert values[("vllm:prefix_cache_queries_total", series)] == "2000"
    assert values[("vllm:spec_decode_num_accepted_tokens_total", series)] == "6"
    assert values[("vllm:request_success_total", tuple(sorted(series + (("finished_reason", "stop"),))))] == "1"
    assert values[("vllm:num_requests_waiting", (("model_name", "qwen3:8b"),))] == "2"
    assert values[("carlegid:gpu_memory_used_bytes", (("gpu", "0"), ("name", "RTX")))] == str(7420 * 1024 * 1024)
    assert ("carlegid:gpu_temperature_celsius", (("gpu", "1"), ("name", "RTX"))) not in values     # unknown
    assert values[("carlegid:gpu_temperature_celsius", (("gpu", "0"), ("name", "RTX")))] == "78"
    assert ("carlegid:strata_expert_hit_rate", (("model_name", "Inkling"),)) in values
    assert "carlegid:gpu_power_watts" in types and not any(name == "carlegid:strata_pcie_share" for name, _, _ in
                                                           samples)
    buckets = [(labels["le"], int(value)) for name, labels, value in samples
               if name == "vllm:time_to_first_token_seconds_bucket" and labels["engine"] == "ollama"]
    assert buckets[-1] == ("+Inf", 1) and [n for _, n in buckets] == sorted(n for _, n in buckets)
    assert helps["vllm:kv_cache_usage_perc"]
    order = [line.split(" ")[2] for line in text.splitlines() if line.startswith("# TYPE ")]
    assert len(order) == len(set(order))                                 # each family declared once, together


def test_an_empty_store_exports_only_what_is_known():
    text = export(inference_metrics.InferenceMetrics())
    types, _, samples = parse(text)
    assert set(types) == {"vllm:num_requests_waiting", "carlegid:live_tokens_per_second"}
    assert ("carlegid:live_tokens_per_second", {}, "0") in samples
    assert export(inference_metrics.InferenceMetrics(), strata={"reachable": False, "hit_rate": 0.5}).count(
        "strata") == 0
