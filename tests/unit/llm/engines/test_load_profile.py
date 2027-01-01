"""
RT-5: one model load measured from its parts (engine/llm/engines/load_profile.py) and its causes told apart
(load_causes.py), with a fake operating system: the phases of llama-server's and vLLM's own log, the disk read and its
rate, the faults, the memory stalls, the residency before and after, the first request and the reads during it; each
cause named only when its numbers show it; the advice names an existing switch only for a cause the model's loads
showed; the profiles reach the live metrics (the first request's record names its load) and the speeds store (kept
across restarts, replaced by id, an older CarlEgid's speeds untouched).
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.llm.engines import load_causes, load_profile
from engine.llm.engines.load_probe import Residency
from engine.llm.speeds import inference_metrics
from engine.llm.speeds.store import Speeds, SpeedStore, forget_stores, store_in

MB = 1 << 20

LLAMA_LOG = """\
0.00.787.306 I srv  llama_server: initializing ...
0.00.788.386 W srv  server_setup: security: no API key is set
0.00.790.681 I srv    load_model: loading model '/models/Big-MoE.gguf'
0.01.568.878 W load: special_eos_id is not in special_eog_ids - the tokenizer config may be incorrect
0.01.595.470 W llama_model_loader: tensor overrides to CPU are used with mmap enabled - consider using --load-mode none for better performance
0.18.457.374 I cmn          init: llama threadpool init, n_threads = 6
0.18.902.459 I srv    load_model: initializing, n_slots = 1, n_ctx_slot = 65536, kv_unified = 'false'
0.18.908.703 I srv  server_run_i: model loaded
0.18.910.334 I srv  server_on_li: listening on http://127.0.0.1:37421
"""

VERBOSE_LOG = """\
0.00.100.000 I srv    load_model: loading model '/models/Dense.gguf'
0.00.400.000 I llama_model_loader: loaded meta data with 40 key-value pairs
0.00.900.000 I load_tensors: loading model tensors, this can take a while... (mmap = true)
0.01.000.000 I load_tensors: offloaded 49/49 layers to GPU
0.04.000.000 I llama_context: constructing llama_context
0.04.500.000 I cmn          init: llama threadpool init, n_threads = 6
0.05.000.000 I srv  server_run_i: model loaded
0.05.001.000 I srv  server_on_li: listening on http://127.0.0.1:41000
"""

VLLM_LOG = """\
INFO 12-18 10:00:01 [default_loader.py:262] Loading weights took 41.27 seconds
INFO 12-18 10:00:02 [gpu_model_runner.py:2000] Model loading took 7.1 GiB and 42.10 seconds
INFO 12-18 10:00:30 [gpu_model_runner.py:2400] Graph capturing finished in 12 secs, took 0.5 GiB
INFO 12-18 10:00:31 [core.py:200] init engine (profile, create kv cache, warmup model) took 25.40 seconds
"""


# --------------------------------------------------------------------------- the log
def test_llama_server_phases_come_from_its_own_timestamps():
    facts = load_profile.log_facts(LLAMA_LOG)
    assert facts["timestamps"] and facts["mmap_cpu_overrides"]
    phases = facts["phases"]
    assert phases["process_s"] == pytest.approx(0.791, abs=1e-3)
    assert phases["metadata_s"] == pytest.approx(0.778, abs=1e-3)
    assert phases["weights_s"] == pytest.approx(16.888, abs=1e-3)       # the slow part of this start
    assert phases["server_s"] == pytest.approx(0.451, abs=1e-3) and phases["listen_s"] == pytest.approx(0.002, abs=1e-3)
    assert "context_s" not in phases                                     # not printed at this verbosity


def test_a_verbose_log_splits_the_weights_from_the_context_and_names_the_layers():
    facts = load_profile.log_facts(VERBOSE_LOG)
    assert facts["phases"]["weights_s"] == pytest.approx(3.6) and facts["phases"]["context_s"] == pytest.approx(0.5)
    assert facts["mmap"] is True and facts["gpu_layers"] == "49/49" and "mmap_cpu_overrides" not in facts


def test_vllm_prints_its_own_durations_and_a_log_without_milestones_says_nothing():
    phases = load_profile.log_facts(VLLM_LOG)["phases"]
    assert phases == {"weights_s": 41.27, "model_load_s": 42.10, "init_s": 25.40, "graphs_s": 12.0}
    assert load_profile.log_facts("Starting server\nready\n") == {"phases": {}, "timestamps": False}
    # a milestone line before the model is opened (another start's tail) is not this start's
    assert "metadata_s" not in load_profile.log_facts("0.00.100.000 W load: x\n")["phases"]


# --------------------------------------------------------------------------- the causes
def profile(**fields):
    base = {"id": "x", "at": 1000.0, "engine": "llamacpp", "model": "big", "ok": True, "load_s": 5.0,
            "weights_mb": 17000.0, "cached_before": 1.0, "evicted_before": 0.0, "read_mb": 10.0, "read_mb_s": 2.0,
            "mem_available_mb": 40000.0, "stall_some_s": 0.0, "stall_full_s": 0.0, "first": {}}
    base.update(fields)
    return base


def named(found):
    return [cause["cause"] for cause in found]


def test_a_fast_warm_load_has_no_cause():
    assert load_causes.causes(profile()) == []


def test_a_cold_page_cache_and_a_slow_disk_are_told_apart():
    cold_fast = profile(load_s=12.0, cached_before=0.05, read_mb=16000.0, read_mb_s=1333.0)
    assert named(load_causes.causes(cold_fast)) == ["cold_cache"]
    cold_slow = profile(load_s=180.0, cached_before=0.0, read_mb=16000.0, read_mb_s=88.0, peak_mb_s=300.0)
    found = load_causes.causes(cold_slow)
    assert named(found) == ["cold_cache", "slow_disk"] and found[1]["evidence"]["read_mb_s"] == 88.0
    # a half-cached file that read little: not cold
    assert load_causes.causes(profile(cached_before=0.4, read_mb=100.0)) == []


def test_memory_pressure_from_stalls_evictions_or_too_little_free_memory():
    assert named(load_causes.causes(profile(load_s=100.0, stall_some_s=9.0))) == ["memory_pressure"]
    assert "memory_pressure" not in named(load_causes.causes(profile(load_s=100.0, stall_some_s=4.0)))   # < 5%
    assert named(load_causes.causes(profile(evicted_before=0.6, cached_before=0.3))) == ["memory_pressure"]
    found = load_causes.causes(profile(mem_available_mb=6000.0, cached_before=0.2))
    assert named(found) == ["memory_pressure"] and found[0]["evidence"]["mem_available_mb"] == 6000.0


def test_a_slow_load_of_cached_weights_is_the_gpu_upload_or_the_init():
    found = load_causes.causes(profile(load_s=40.0, cached_before=0.99, read_mb=50.0, phases={"weights_s": 35.0}))
    assert named(found) == ["gpu_transfer_or_init"] and found[0]["evidence"]["phases"] == {"weights_s": 35.0}


def test_the_first_request_shows_lazy_weight_reads_and_a_long_prompt():
    first = {"prompt_tokens": 12421, "fresh_tokens": 12421, "prompt_ms": 259000.0, "prompt_tps": 47.9,
             "read_mb": 9000.0, "majflt": 120000}
    assert named(load_causes.causes(profile(first=first))) == ["lazy_weight_reads", "long_first_prompt"]
    assert load_causes.causes(profile(first={"prompt_ms": 900.0, "read_mb": 20.0})) == []


def test_the_advice_names_an_existing_switch_only_for_a_cause_shown():
    lazy = profile(first={"read_mb": 9000.0, "prompt_ms": 259000.0}, log={"mmap_cpu_overrides": True})
    lazy["causes"] = load_causes.causes(lazy)
    cold = profile(cached_before=0.0, read_mb=16000.0, load_s=20.0, read_mb_s=800.0)
    cold["causes"] = load_causes.causes(cold)
    settings = [row["setting"] for row in load_causes.advice([lazy, cold], budget_mb=24576)]
    assert settings == ["engines.page_cache_warm", "llamacpp.mmap"]
    assert load_causes.advice([cold], budget_mb=8000) == []          # the weights do not fit the warming budget
    fine = profile()
    fine["causes"] = []
    assert load_causes.advice([fine]) == []
    pressed = profile(load_s=100.0, stall_some_s=20.0, cached_before=0.0, read_mb=16000.0)
    pressed["causes"] = load_causes.causes(pressed)
    assert [row["setting"] for row in load_causes.advice([pressed])] == ["llamacpp.mlock"]   # never warm under it
    vllm = dict(lazy, engine="vllm")
    assert "llamacpp.mmap" not in [row["setting"] for row in load_causes.advice([vllm])]


def test_the_summary_per_model_the_most_loaded_first():
    rows = [profile(id=str(i), at=1000.0 + i, load_s=t, model="big") for i, t in enumerate((3.0, 7.0, 83.0, 252.0))]
    rows.append(profile(id="f", at=2000.0, ok=False, load_s=600.0, model="big"))
    rows.append(profile(id="s", at=1500.0, load_s=2.0, model="small"))
    for row in rows:
        row["causes"] = load_causes.causes(row)
    summary = load_causes.summary(rows)
    assert [row["model"] for row in summary] == ["big", "small"]
    big = summary[0]
    assert big["loads"] == 5 and big["failed"] == 1 and big["last"]["id"] == "f"
    assert big["load_s"] == {"median": 45.0, "p95": 252.0, "min": 3.0, "max": 252.0}


# --------------------------------------------------------------------------- the watch
class FakeProbe:
    """load_probe's readers over numbers the test moves."""

    def __init__(self):
        self.cached, self.evicted, self.size = 0.1, 0.0, 4096 * MB
        self.io = {"read_bytes": 0, "rchar": 0, "majflt": 0}
        self.mem = {"available_mb": 30000.0, "swap_free_mb": 8000.0, "stall_some_s": 100.0, "stall_full_s": 50.0,
                    "pressure_avg10": 0.0}
        self.alive = True
        self.groups: list[int] = []

    def residency(self, paths):
        return Residency(files=1, bytes=self.size, sampled_bytes=128 * MB, cached_share=self.cached,
                         evicted_share=self.evicted, method="cachestat", cost_us=50.0)

    def process(self, pids):
        return dict(self.io) if self.alive and pids else None

    def group(self, pgid):
        self.groups.append(pgid)
        return [pgid, pgid + 1]

    def memory(self):
        return dict(self.mem)


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def watched(tmp_path, probe, clock, *, engine="llamacpp", log_text=LLAMA_LOG, machine="m1", group=False):
    log = tmp_path / "server.log"
    log.write_text("older run\n" + log_text)
    return load_profile.LoadWatch(engine, "big", ["/models/Big-MoE.gguf"], log=str(log), log_offset=len("older run\n"),
                                  data_dir=tmp_path / "data", machine=machine, group=group, probe=probe, clock=clock,
                                  wall=lambda: 1_700_000_000.0)


def run_load(watch, probe, clock, *, seconds=20.0, read_mb=3600, steps=4):
    watch.before()
    watch.started(4242)
    for step in range(1, steps + 1):
        clock.now += seconds / steps
        probe.io["read_bytes"] += read_mb * MB // steps
        probe.io["majflt"] += 10
        probe.mem["available_mb"] -= 1000
        watch.sample()
    probe.mem["stall_some_s"] += 0.5
    return watch.finish(True)


def test_a_watched_load_gives_every_part_apart(tmp_path):
    probe, clock = FakeProbe(), Clock()
    watch = watched(tmp_path, probe, clock)
    found = run_load(watch, probe, clock)
    assert found["ok"] and found["load_s"] == 20.0 and found["weights_mb"] == 4096.0
    assert found["cached_before"] == 0.1 and found["cached_after"] == 0.1 and found["residency_method"] == "cachestat"
    assert found["read_mb"] == 3600.0 and found["read_mb_s"] == 180.0 and found["peak_mb_s"] == 180.0
    assert found["majflt"] == 40 and found["mem_available_mb"] == 30000.0 and found["mem_available_min_mb"] == 26000.0
    assert found["stall_some_s"] == 0.5 and found["stall_full_s"] == 0.0
    assert found["phases"]["weights_s"] == pytest.approx(16.888, abs=1e-3)   # only this start's part of the log
    assert found["log"]["mmap_cpu_overrides"] is True
    assert named(found["causes"]) == ["cold_cache", "slow_disk"]
    assert set(found["cost_us"]) == {"before", "samples", "finish"}
    json.dumps(found)                                                   # stored and served as it is


def test_the_first_request_after_the_load_and_the_reads_during_it(tmp_path):
    probe, clock = FakeProbe(), Clock()
    probe.cached = 1.0
    watch = watched(tmp_path, probe, clock)
    run_load(watch, probe, clock, seconds=4.0, read_mb=10)
    assert watch.awaiting_first("big") and watch.awaiting_first("any alias")     # llama-server: aliases share it
    clock.now += 300
    probe.io["read_bytes"] += 2500 * MB
    probe.io["majflt"] += 64000
    record = {"prompt_tokens": 12421, "fresh_tokens": 12421, "prompt_ms": 259300.0, "ttft_ms": 260000.0}
    found = watch.first_request(record)
    assert found["first"] == {"prompt_tokens": 12421, "fresh_tokens": 12421, "prompt_ms": 259300.0,
                              "prompt_tps": 47.9, "ttft_ms": 260000.0, "after_ready_s": 300.0, "read_mb": 2500.0,
                              "majflt": 64000}
    assert named(found["causes"]) == ["lazy_weight_reads", "long_first_prompt"]
    assert not watch.awaiting_first("big")                                       # only once


def test_a_first_request_of_another_model_late_or_after_the_server_died_is_not_the_loads(tmp_path):
    probe, clock = FakeProbe(), Clock()
    watch = watched(tmp_path, probe, clock, engine="vllm", log_text=VLLM_LOG, group=True)
    run_load(watch, probe, clock)
    assert probe.groups == [4242] * len(probe.groups) and probe.groups      # its whole process group
    assert watch.awaiting_first("big@vllm") and not watch.awaiting_first("other@vllm")
    probe.alive = False
    assert not watch.awaiting_first("big@vllm")
    probe.alive = True
    clock.now += load_profile.FIRST_WITHIN_S + 1
    assert not watch.awaiting_first("big@vllm")


def test_a_failed_load_is_measured_without_the_residency_after(tmp_path):
    probe, clock = FakeProbe(), Clock()
    watch = watched(tmp_path, probe, clock)
    watch.before()
    watch.started(77)
    clock.now += 3
    probe.alive = False                                                 # it exited
    found = watch.finish(False, "BackendUnavailable: llama-server exited at startup")
    assert not found["ok"] and "cached_after" not in found and found["load_s"] == 3.0
    assert found["reason"].startswith("BackendUnavailable") and not watch.awaiting_first("big")


# --------------------------------------------------------------------------- where it goes
@pytest.fixture()
def fresh_metrics():
    store = inference_metrics.reset()
    yield store
    inference_metrics.reset()


def record_of(engine, model="big", status="ok"):
    return {"id": 1, "started": 0.0, "client": "chat", "model": model, "engine": engine, "stream": True,
            "status": status, "error": "", "prompt_tokens": 500, "cached_tokens": 0, "fresh_tokens": 500,
            "generated_tokens": 10, "queue_ms": None, "load_ms": None, "ttft_ms": 900.0, "prompt_ms": 800.0,
            "decode_ms": 100.0, "decode_measured": False, "e2e_ms": 1000.0, "itl_ms": 10.0, "tokens_per_s": 100.0,
            "prompt_tokens_per_s": 625.0, "draft_tokens": None, "accepted_tokens": None, "acceptance": None,
            "drafter": None, "context": None, "context_fill": None, **inference_metrics.NO_ROUTE}


def test_publish_feeds_the_live_metrics_and_the_first_answered_request(tmp_path, fresh_metrics):
    forget_stores()
    probe, clock = FakeProbe(), Clock()
    watch = watched(tmp_path, probe, clock)
    run_load(watch, probe, clock)
    asyncio.run(load_profile.publish(watch))
    assert list(fresh_metrics.loads) == [watch.profile] and fresh_metrics.snapshot()["loads"] == [watch.profile]
    failed = fresh_metrics.add(record_of("llama-server", status="error"))
    other = fresh_metrics.add(record_of("ollama"))
    assert "load_profile" not in failed and "load_profile" not in other            # neither is the first answer
    first = fresh_metrics.add(record_of("llama-server"))
    assert first["load_profile"] == watch.profile["id"] and watch.profile["first"]["prompt_ms"] == 800.0
    assert "load_profile" not in fresh_metrics.add(record_of("llama-server"))     # only the first
    saved = store_in(tmp_path / "data").loads("m1")
    assert [row["id"] for row in saved] == [watch.profile["id"]] and saved[0]["first"]["prompt_tokens"] == 500


def test_a_failed_load_never_waits_for_a_first_request(tmp_path, fresh_metrics):
    probe, clock = FakeProbe(), Clock()
    watch = watched(tmp_path, probe, clock)
    watch.before()
    watch.started(5)
    watch.finish(False, "timeout")
    asyncio.run(load_profile.publish(watch))
    assert fresh_metrics.first_pending == {} and fresh_metrics.loads[0]["ok"] is False


def test_the_machine_key_from_the_card_when_the_caller_has_none(tmp_path, fresh_metrics, monkeypatch):
    from engine.llm.speeds import machine

    monkeypatch.setattr(machine, "_MACHINE", [])
    probe, clock = FakeProbe(), Clock()
    watch = watched(tmp_path, probe, clock, machine="")
    run_load(watch, probe, clock)

    async def gpu():
        return SimpleNamespace(total_mb=8192, free_mb=8000, available=True)
    asyncio.run(load_profile.publish(watch, gpu))
    assert watch.machine.endswith(("-gpu8g-x86_64", "-gpu8g-aarch64")) or "-gpu8g-" in watch.machine
    assert store_in(tmp_path / "data").loads(watch.machine)[0]["id"] == watch.profile["id"]


def test_the_speeds_store_keeps_the_last_loads_by_id_and_its_speeds_untouched(tmp_path):
    file = tmp_path / "speeds.json"
    store = SpeedStore(file)
    for _ in range(3):
        store.record_call("big", "m1", 2000, 2.0, 200, 4.0)
    before = Speeds.from_entry(store.entry("big", "m1"))
    for index in range(25):
        store.record_load("big", "m1", {"id": f"l{index}", "at": float(index), "load_s": 3.0}, keep=20)
    store.record_load("big", "m1", {"id": "l24", "at": 24.0, "load_s": 3.0, "first": {"prompt_ms": 5.0}}, keep=20)
    store.record_load("big", "m2", {"id": "other", "at": 1.0}, keep=20)
    store.record_load("", "m1", {"id": "nameless"})
    rows = store.loads("m1")
    assert [row["id"] for row in rows] == [f"l{index}" for index in range(5, 25)]
    assert rows[-1]["first"] == {"prompt_ms": 5.0} and len(store.loads()) == 21
    after = Speeds.from_entry(SpeedStore(file).entry("big", "m1"))            # read back as after a restart
    assert before == after and after is not None
    assert len(SpeedStore(file).loads("m1")) == 20


def test_the_switch_and_recent_merge_the_store_with_the_live_loads(tmp_path, fresh_metrics):
    forget_stores()
    assert load_profile.enabled(SimpleNamespace()) and not load_profile.enabled(SimpleNamespace(load_profile=False))
    store_in(tmp_path).record_load("big", "m1", {"id": "a", "at": 2.0}, keep=20)
    fresh_metrics.add_load({"id": "b", "at": 1.0})
    fresh_metrics.add_load({"id": "a", "at": 2.0, "first": {}})
    rows = load_profile.recent(tmp_path, "m1")
    assert [row["id"] for row in rows] == ["b", "a"] and rows[1] == {"id": "a", "at": 2.0, "first": {}}
