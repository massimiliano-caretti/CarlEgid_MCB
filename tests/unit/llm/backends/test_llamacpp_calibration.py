"""
P3-17: bounded self-calibration of llama-server's -t / -tb / -ub (engine/llm/backends/llamacpp/calibration/).

No GPU, no model, no real llama-server: the search runs on simulated timings, the starts on a fake server process.
  1. search: candidates from the core counts; baseline first; a faster candidate is adopted, a slower one rejected,
     a far slower first sample rejected at once; a busy CPU explores nothing; the budget bounds the starts; samples
     at another layer count are never compared; a simulated machine converges to its best options;
  2. command line: --threads-batch / --ubatch-size only when the build lists them;
  3. backend: off = the command line as before and no file; on = a trial at a natural start, persisted per
     fingerprint + model; a trial that fails to start falls back to the incumbent in the same start (no crash);
     a request's sample is kept only when the machine stayed idle; options the user set are never searched.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import pytest

from engine.core.settings import LlamaCppSettings
from engine.llm.backends import llamacpp as lb
from engine.llm.backends.llamacpp import process as process_module
from engine.llm.backends.llamacpp.calibration import probe, search
from engine.llm.backends.llamacpp.calibration.search import TuneConfig
from engine.llm.backends.llamacpp.calibration.store import FILE_NAME
from engine.llm.backends.llamacpp.common import BackendUnavailable
from engine.llm.backends.llamacpp.server_args import ServerFeatures, build_server_args
from tests.unit.llm.backends.test_llamacpp_backend import StubOllama, gpu_probe, gguf, moe_show  # noqa: F401

LAYERS = 20
ALL_FLAGS = {"--threads", "--threads-batch", "--ubatch-size", "--n-cpu-moe", "--parallel", "--flash-attn"}


def timings(decode: float, prefill: float, predicted: int = 200, prompt: int = 2000) -> dict:
    return {"predicted_n": predicted, "predicted_ms": predicted / decode * 1000,
            "prompt_n": prompt, "prompt_ms": prompt / prefill * 1000}


def simulated_machine(config: TuneConfig) -> tuple[float, float]:
    """An 8-core / 16-thread CPU: generation best at 6 threads, prompt reading best at 16 threads and ubatch 2048."""
    threads = config.threads or 8
    decode = {8: 20.0, 6: 23.0, 4: 18.0}.get(threads, 15.0)
    batch_threads = config.threads_batch or threads
    prefill = 300.0 * (1.25 if batch_threads == 16 else 1.0) * {0: 1.0, 1024: 1.2, 2048: 1.4}[config.ubatch]
    return decode, prefill


def run_starts(state: dict, starts: int, requests: int = 3, idle: bool = True) -> list[tuple[TuneConfig, bool]]:
    seen = []
    for _ in range(starts):
        config, trial = search.choose(state, LAYERS, idle)
        seen.append((config, trial))
        for _ in range(requests):
            search.record(state, config, LAYERS, search.sample_from_timings(timings(*simulated_machine(config))))
    return seen


# --------------------------------------------------------------------------- #
# 1. Search
# --------------------------------------------------------------------------- #

def test_candidates_come_from_the_core_counts():
    assert search.candidate_values("threads", 8, 16) == [8, 6, 4]
    assert search.candidate_values("threads_batch", 8, 16) == [8, 16]
    assert search.candidate_values("threads_batch", 4, 4) == [4]
    assert search.candidate_values("threads", 1, 1) == [1]
    assert search.candidate_values("ubatch", 8, 16) == [1024, 2048]


def test_samples_need_enough_tokens():
    assert search.sample_from_timings(timings(20, 300)) == {"decode": 20.0, "prefill": 300.0}
    assert search.sample_from_timings(timings(20, 300, predicted=5, prompt=40)) == {}
    assert search.sample_from_timings({"predicted_n": 100, "predicted_ms": 0}) == {}
    assert search.sample_from_timings(None) == {}


def test_the_incumbent_baseline_comes_first_and_carries_no_risk():
    state = search.new_state(8, 16)
    config, trial = search.choose(state, LAYERS, idle=True)
    assert config == TuneConfig() and not trial


def test_a_simulated_machine_converges_to_its_best_options_within_the_budget():
    state = search.new_state(8, 16)
    seen = run_starts(state, search.MAX_EXPLORATION_STARTS + 5)
    assert state["settled"]
    assert search.incumbent(state) == TuneConfig(threads=6, threads_batch=16, ubatch=2048)
    assert sum(1 for _, trial in seen if trial) <= 7                     # 3 + 2 + 2 candidates at most
    assert state["starts"] <= search.MAX_EXPLORATION_STARTS
    assert [h["event"] for h in state["history"]].count("adopted") == 4          # t6, tb16, ub1024, then ub2048
    # settled: every later start is the incumbent and no trial
    assert all(not trial for _, trial in run_starts(state, 3))


def test_a_busy_cpu_explores_nothing():
    state = search.new_state(8, 16)
    run_starts(state, 2)                                    # baseline gathered
    for _ in range(5):
        config, trial = search.choose(state, LAYERS, idle=False)
        assert config == TuneConfig() and not trial
    assert state["trial"] is None


def test_a_far_slower_first_sample_rejects_the_trial_at_once():
    state = search.new_state(8, 16)
    run_starts(state, 1)
    config, trial = search.choose(state, LAYERS, idle=True)
    assert trial and config.threads == 8
    outcome = search.record(state, config, LAYERS, search.sample_from_timings(timings(10.0, 300)))
    assert outcome == "rejected" and config.label in state["rejected"] and state["trial"] is None


def test_a_candidate_within_the_noise_margin_is_rejected():
    state = search.new_state(8, 16)
    run_starts(state, 1)
    config, _ = search.choose(state, LAYERS, idle=True)
    outcomes = [search.record(state, config, LAYERS, search.sample_from_timings(timings(20.4, 300)))
                for _ in range(search.MIN_SAMPLES)]
    assert outcomes[-1] == "rejected" and search.incumbent(state) == TuneConfig()


def test_samples_at_another_layer_count_are_never_compared():
    state = search.new_state(8, 16)
    run_starts(state, 1)
    config, trial = search.choose(state, LAYERS, idle=True)
    for _ in range(5):                                      # a slow trial, but at another plan: no verdict
        assert search.record(state, config, LAYERS + 4, search.sample_from_timings(timings(5.0, 100))) is None
    assert state["trial"] == config.to_dict()
    # a start at a layer count without a baseline runs the incumbent first
    assert search.choose(state, LAYERS + 4, idle=True) == (TuneConfig(), False)


def test_an_inconclusive_trial_is_dropped_after_its_starts():
    state = search.new_state(8, 16)
    run_starts(state, 1)
    first, _ = search.choose(state, LAYERS, idle=True)
    for _ in range(search.MAX_TRIAL_STARTS - 1):
        assert search.choose(state, LAYERS, idle=True) == (first, True)     # no sample: the same trial again
    second, trial = search.choose(state, LAYERS, idle=True)
    assert trial and second != first and state["rejected"][first.label] == "inconclusive"


def test_fixed_options_are_never_searched():
    state = search.new_state(8, 16, fixed=("threads", "ubatch"))
    assert [s["option"] for s in state["stages"]] == ["threads_batch"]
    assert search.new_state(8, 16, fixed=("threads", "threads_batch", "ubatch"))["settled"]


def test_a_failed_start_is_never_tried_again():
    state = search.new_state(8, 16)
    run_starts(state, 1)
    config, _ = search.choose(state, LAYERS, idle=True)
    search.failed(state, config, "out of memory")
    assert state["trial"] is None and "start failed" in state["rejected"][config.label]
    later = run_starts(state, search.MAX_EXPLORATION_STARTS)
    assert config not in [c for c, trial in later if trial]


# --------------------------------------------------------------------------- #
# 2. Command line
# --------------------------------------------------------------------------- #

def test_batch_threads_and_ubatch_only_when_the_build_lists_them():
    profile = lb.ModelProfile(name="m", gguf_path="/x", block_count=4)
    args = build_server_args("llama-server", profile, host="h", port=1, context=4096, cpu_moe_layers=0,
                             features=ServerFeatures(set(ALL_FLAGS)), threads=6, threads_batch=16, ubatch=2048)
    assert args[args.index("--threads") + 1] == "6"
    assert args[args.index("--threads-batch") + 1] == "16" and args[args.index("--ubatch-size") + 1] == "2048"
    old = build_server_args("llama-server", profile, host="h", port=1, context=4096, cpu_moe_layers=0,
                            features=ServerFeatures({"--threads"}), threads_batch=16, ubatch=2048)
    assert "--threads-batch" not in old and "--ubatch-size" not in old and "--threads" not in old


# --------------------------------------------------------------------------- #
# 3. Backend
# --------------------------------------------------------------------------- #

class FakeProcess:
    """A llama-server that is ready at once, or fails to start when its arguments match FakeProcess.fail."""
    started: list[list[str]] = []
    fail = staticmethod(lambda args: False)

    def __init__(self, args, log_file, host, port, model, context, cpu_moe_layers):
        self.args, self.model, self.context, self.cpu_moe_layers = args, model, context, cpu_moe_layers
        self.base_url, self.vram_mb, self.kv_pool, self.calibration, self.pid = f"http://{host}:{port}", 0, None, None, None
        self.alive = False

    def start(self):
        FakeProcess.started.append(self.args)
        self.alive = True

    async def wait_ready(self, timeout_s):
        if FakeProcess.fail(self.args):
            raise BackendUnavailable("llama-server exited at startup (out of memory)")

    async def stop(self):
        self.alive = False


@pytest.fixture()
def fake_process(monkeypatch):
    FakeProcess.started, FakeProcess.fail = [], staticmethod(lambda args: False)
    monkeypatch.setattr(process_module, "LlamaServerProcess", FakeProcess)
    monkeypatch.setattr(probe, "core_counts", lambda: (8, 16))
    monkeypatch.setattr(probe, "fingerprint", lambda gpu_total_mb, binary: "machine-A")

    async def idle(window_s=probe.START_WINDOW_S):
        return 0.0
    monkeypatch.setattr(probe, "other_cpu_share", idle)
    return FakeProcess


def backend_for(tmp_path, gguf, **overrides) -> lb.LlamaCppBackend:  # noqa: F811
    binary = tmp_path / "llama-server"
    binary.write_text("#!/bin/sh\n", encoding="utf-8")
    binary.chmod(0o755)
    settings = replace(LlamaCppSettings(), binary=str(binary), models=["moe"], **overrides)
    backend = lb.LlamaCppBackend(settings, StubOllama({"moe": moe_show(str(gguf))}), tmp_path / "data",
                                 default_context=4096, gpu_probe=gpu_probe(4096, 3500), which=lambda name: None)

    async def features(binary):
        return ServerFeatures(set(ALL_FLAGS))
    backend.features = features
    return backend


def start(backend) -> FakeProcess:
    async def main():
        await backend._ensure_server("moe", 4096)
        server = backend._server
        backend._server = None                               # the next call is a new natural start
        return server
    return asyncio.run(main())


def value(args: list[str], flag: str) -> str | None:
    return args[args.index(flag) + 1] if flag in args else None


def test_off_keeps_the_command_line_and_writes_nothing(tmp_path, gguf, fake_process):  # noqa: F811
    backend = backend_for(tmp_path, gguf, threads=5)
    for _ in range(3):
        server = start(backend)
    assert value(server.args, "--threads") == "5"
    assert "--threads-batch" not in server.args and "--ubatch-size" not in server.args
    assert not (tmp_path / "data" / FILE_NAME).exists()
    assert backend.calibration_status() == {"enabled": False, "entries": {}}


def test_on_a_natural_start_tries_a_candidate_and_persists_it(tmp_path, gguf, fake_process):  # noqa: F811
    backend = backend_for(tmp_path, gguf, self_calibration=True)
    first = start(backend)
    assert not first.calibration.trial and "--threads" not in first.args        # the baseline: defaults
    for _ in range(search.MIN_SAMPLES):
        search.record(backend._calibration_store().get(first.calibration.key), first.calibration.config,
                      first.cpu_moe_layers, {"decode": 20.0, "prefill": 300.0})
    second = start(backend)
    assert second.calibration.trial and value(second.args, "--threads") == "8"
    saved = json.loads((tmp_path / "data" / FILE_NAME).read_text())["entries"]
    assert list(saved) == ["machine-A|moe"] and saved["machine-A|moe"]["trial"]["threads"] == 8


def test_a_trial_that_fails_to_start_falls_back_in_the_same_start(tmp_path, gguf, fake_process):  # noqa: F811
    backend = backend_for(tmp_path, gguf, self_calibration=True)
    store = backend._calibration_store()
    key = store.key("machine-A", "moe")
    state = {**search.new_state(8, 16, fixed=()), "fixed": []}
    state["stages"] = state["stages"][2:]                          # straight to the ubatch stage
    layers = start(backend).cpu_moe_layers
    state["samples"] = {TuneConfig().label: [{"layers": layers, "decode": 20.0, "prefill": 300.0}] * 3}
    store.put(key, state)
    fake_process.fail = staticmethod(lambda args: value(args, "--ubatch-size") == "1024")
    server = start(backend)
    assert [value(a, "--ubatch-size") for a in fake_process.started[-2:]] == ["1024", None]
    assert server.alive and not server.calibration.trial and backend._crashes == []
    assert "start failed" in store.get(key)["rejected"]["t0-tb0-ub1024"]
    assert value(start(backend).args, "--ubatch-size") == "2048"   # the next candidate at the next start


def test_a_sample_is_kept_only_when_the_machine_stayed_idle(tmp_path, gguf, fake_process, monkeypatch):  # noqa: F811
    backend = backend_for(tmp_path, gguf, self_calibration=True)

    async def main(share):
        await backend._ensure_server("moe", 4096)
        monkeypatch.setattr(probe.CpuWindow, "other_share", lambda self: share)
        backend._active = 1
        ticket = backend._calibration_window()
        backend._calibration_observe(ticket, timings(20.0, 300.0))
        backend._active = 0
        return backend._calibration_store().get(backend._server.calibration.key)

    busy = asyncio.run(main(0.6))
    assert busy["samples"] == {}
    idle = asyncio.run(main(0.02))
    assert idle["samples"][TuneConfig().label][0]["decode"] == 20.0


def test_options_the_user_set_are_never_searched(tmp_path, gguf, fake_process):  # noqa: F811
    backend = backend_for(tmp_path, gguf, self_calibration=True, threads=6, extra_args=["-ub", "512"])
    server = start(backend)
    state = backend._calibration_store().get(server.calibration.key)
    assert [s["option"] for s in state["stages"]] == ["threads_batch"]
    assert value(server.args, "--threads") == "6"


def test_the_probe_reads_this_machine_without_a_model():
    physical, logical = probe.core_counts()
    assert 1 <= physical <= logical
    share = asyncio.run(probe.other_cpu_share(0.05))
    assert share is None or share >= 0.0
    window = probe.CpuWindow.open(None)
    assert window is None or (window.other_share() or 0.0) >= 0.0
    assert probe.fingerprint(8192, "/nonexistent") == probe.fingerprint(8192, "/nonexistent")
    assert probe.fingerprint(8192, "/nonexistent") != probe.fingerprint(16384, "/nonexistent")
    assert not probe.is_idle(None) and probe.is_idle(0.0) and not probe.is_idle(0.5)
