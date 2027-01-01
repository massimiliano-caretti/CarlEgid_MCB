"""
What the inference servers say about themselves (engine/maintenance/engine_probes.py), with fakes (no server):

- the probe cache: a fresh reading is answered from memory, a stale one at once while one refresh runs, only the
  first reading of an address is waited for (briefly); a probe that fails or hangs is None; old addresses leave;
- llama-server: /slots gives each slot's context fill and never a text field; /metrics' counters (501 without
  --metrics: unknown); a server that is not running is None;
- vLLM's /metrics under its names (and the older gpu_ names), only when remote_models.vllm is on;
- the MoE placement of the running llama-server's model: which layers keep their experts on the GPU, which in RAM.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.maintenance import engine_probes
from engine.maintenance.engine_probes import ProbeCache, parse_slots, prometheus_values

LLAMA_METRICS = """# HELP llamacpp:prompt_tokens_total Number of prompt tokens processed.
# TYPE llamacpp:prompt_tokens_total counter
llamacpp:prompt_tokens_total 72000
llamacpp:prompt_tokens_cached_total 52200
llamacpp:spec_decode_num_draft_tokens_total 1560
llamacpp:spec_decode_num_accepted_tokens_total 1140
llamacpp:requests_processing 1
llamacpp:not_wanted 5
"""
VLLM_METRICS = """vllm:num_requests_running{model_name="m"} 2
vllm:num_requests_waiting{model_name="m"} 1
vllm:gpu_cache_usage_perc{model_name="m"} 0.25
vllm:prefix_cache_queries_total{model_name="m"} 1000
vllm:prefix_cache_hits_total{model_name="m"} 600
vllm:spec_decode_num_draft_tokens_total{model_name="m"} 40
vllm:spec_decode_num_accepted_tokens_total{model_name="m"} 30
vllm:generation_tokens_total{model_name="m",engine="0"} 50
vllm:generation_tokens_total{model_name="m",engine="1"} 70
vllm:time_to_first_token_seconds_bucket{le="0.1"} NaN
"""


class Clock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


# --------------------------------------------------------------------------- #
# The cache
# --------------------------------------------------------------------------- #

def test_a_fresh_reading_is_cached_and_a_stale_one_answers_while_it_refreshes():
    clock, reads = Clock(), []

    async def reader():
        reads.append(clock.now)
        return len(reads)

    async def run():
        cache = ProbeCache(clock)
        first = await cache.get("a", reader)                  # the first reading: waited for
        again = await cache.get("a", reader)                  # fresh: from memory
        clock.now += engine_probes.PROBE_EVERY_S
        stale = await cache.get("a", reader)                  # stale: the old value, a refresh started
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        fresh = await cache.get("a", reader)
        return first, again, stale, fresh

    assert asyncio.run(run()) == (1, 1, 1, 2) and len(reads) == 2


def test_a_probe_that_fails_or_hangs_is_unknown_and_old_addresses_leave(monkeypatch):
    monkeypatch.setattr(engine_probes, "TIMEOUT_S", 0.01)
    clock = Clock()

    async def broken():
        raise OSError("refused")

    async def hanging():
        await asyncio.sleep(5)

    async def run():
        cache = ProbeCache(clock)
        failed = await cache.get("broken", broken)
        slow = await cache.get("slow", hanging)
        clock.now += engine_probes.FORGET_S + 1
        await cache.get("new", broken)
        keys = sorted(cache._entries)
        for entry in cache._entries.values():
            if entry["task"] is not None:
                entry["task"].cancel()
        return failed, slow, keys

    failed, slow, keys = asyncio.run(run())
    assert failed is None and slow is None and keys == ["new"]


def test_the_application_keeps_one_probe_cache():
    state = SimpleNamespace()
    assert engine_probes.shared_probes(state) is engine_probes.shared_probes(state)


# --------------------------------------------------------------------------- #
# llama-server, vLLM
# --------------------------------------------------------------------------- #

def test_slots_give_their_fill_and_never_a_text_field():
    rows = parse_slots([{"id": 0, "n_ctx": 32768, "n_prompt_tokens": 9300, "is_processing": True, "speculative": True,
                         "n_prompt_tokens_cache": 8700, "prompt": "a secret", "next_token": {"text": "x"}},
                        {"id": 1, "n_ctx": 32768, "n_past": 100}, {"id": 2}, "junk"])
    assert rows[0] == {"id": 0, "n_ctx": 32768, "tokens": 9300, "processing": True, "speculative": True,
                       "cached": 8700, "fill": round(9300 / 32768, 4)}
    assert rows[1]["tokens"] == 100 and rows[2]["fill"] is None and len(rows) == 3
    assert parse_slots({"error": "not a list"}) is None


def test_prometheus_text_is_read_by_name_and_summed_over_labels():
    values = prometheus_values(VLLM_METRICS, engine_probes.VLLM_NAMES.get)
    assert values["generated"] == 120 and values["kv_cache_usage"] == 0.25 and values["running"] == 2
    assert "ttft" not in values
    llama = prometheus_values(LLAMA_METRICS, lambda name: name[9:] if name.startswith("llamacpp:") else None)
    assert llama["prompt_tokens_cached_total"] == 52200 and llama["not_wanted"] == 5


def services(server=None, profiles=None, vllm=None):
    return SimpleNamespace(llamacpp=SimpleNamespace(_server=server, _profiles=profiles or {}),
                           settings=SimpleNamespace(remote_models=SimpleNamespace(vllm=vllm)))


def answers(routes):
    async def fake_get(url):
        for suffix, answer in routes.items():
            if url.endswith(suffix):
                return answer
        return None
    return fake_get


def test_llama_server_s_slots_and_counters(monkeypatch):
    server = SimpleNamespace(alive=True, base_url="http://127.0.0.1:8790", model="Q.gguf", context=32768,
                             speculation="mtp", pid=4242)
    monkeypatch.setattr(engine_probes, "_get", answers({
        "/slots": (200, '[{"id": 0, "n_ctx": 32768, "n_prompt_tokens": 8192}]'), "/metrics": (200, LLAMA_METRICS)}))
    view = asyncio.run(engine_probes.llama_server(services(server), ProbeCache()))
    assert view["model"] == "Q.gguf" and view["speculation"] == "mtp" and view["kv_cache_usage"] == 0.25
    assert view["metrics"]["spec_decode_num_accepted_tokens_total"] == 1140 and "not_wanted" not in view["metrics"]
    monkeypatch.setattr(engine_probes, "_get", answers({"/slots": (501, "{}"), "/metrics": (501, "")}))
    view = asyncio.run(engine_probes.llama_server(services(server), ProbeCache()))
    assert view["slots"] is None and view["metrics"] is None and view["kv_cache_usage"] is None
    assert asyncio.run(engine_probes.llama_server(services(None), ProbeCache())) is None
    stopped = SimpleNamespace(alive=False, base_url="http://127.0.0.1:8790")
    assert asyncio.run(engine_probes.llama_server(services(stopped), ProbeCache())) is None


def test_vllm_is_read_only_when_it_is_on(monkeypatch):
    monkeypatch.setattr(engine_probes, "_get", answers({"/metrics": (200, VLLM_METRICS)}))
    on = {"enabled": True, "url": "http://127.0.0.1:8000/v1", "model_id": "Qwen/Qwen3-8B"}
    view = asyncio.run(engine_probes.vllm(services(vllm=on), ProbeCache()))
    assert view["url"] == "http://127.0.0.1:8000" and view["model"] == "Qwen/Qwen3-8B"
    assert view["metrics"]["prefix_hit_rate"] == 0.6 and view["metrics"]["acceptance"] == 0.75
    assert asyncio.run(engine_probes.vllm(services(vllm={"enabled": False, "url": "x"}), ProbeCache())) is None
    assert asyncio.run(engine_probes.vllm(services(), ProbeCache())) is None
    monkeypatch.setattr(engine_probes, "_get", answers({}))
    assert asyncio.run(engine_probes.vllm(services(vllm=on), ProbeCache()))["metrics"] is None


def test_strata_is_read_only_when_it_is_on():
    assert asyncio.run(engine_probes.strata(services(), ProbeCache())) is None


# --------------------------------------------------------------------------- #
# MoE placement
# --------------------------------------------------------------------------- #

def test_the_moe_placement_says_which_layers_keep_their_experts_on_the_gpu():
    from engine.llm.backends.llamacpp.profile import ModelProfile

    profile = ModelProfile(name="moe", gguf_path="/x", block_count=6, expert_count=8)
    profile.expert_bytes = [100 * engine_probes.MB] * 6
    server = SimpleNamespace(alive=True, model="moe", cpu_moe_layers=2)
    view = engine_probes.moe(services(server, {"moe": profile}))
    assert [row["where"] for row in view["layers"]] == ["ram", "ram", "gpu", "gpu", "gpu", "gpu"]
    assert (view["gpu_layers"], view["ram_layers"], view["experts"]) == (4, 2, 8)
    assert view["gpu_expert_mb"] == 400.0 and view["ram_expert_mb"] == 200.0 and view["layers"][0]["runs"] == 1
    dense = ModelProfile(name="dense", gguf_path="/y", block_count=6, expert_count=0)
    assert engine_probes.moe(services(SimpleNamespace(alive=True, model="dense"), {"dense": dense})) is None
    assert engine_probes.moe(services(None)) is None


@pytest.mark.parametrize("body", ["not json", "[]"])
def test_a_slots_answer_that_is_not_a_list_is_unknown(monkeypatch, body):
    server = SimpleNamespace(alive=True, base_url="http://127.0.0.1:8790", model="Q.gguf")
    monkeypatch.setattr(engine_probes, "_get", answers({"/slots": (200, body), "/metrics": None}))
    view = asyncio.run(engine_probes.llama_server(services(server), ProbeCache()))
    assert view["kv_cache_usage"] is None and view["metrics"] is None
