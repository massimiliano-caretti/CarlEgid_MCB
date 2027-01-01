"""
A vLLM start refused because its KV cache cannot hold one request of --max-model-len (engine/llm/engines/vllm_fit.py):
started once more at the length vLLM's own output estimates, rounded down; never for another failure, another engine,
a second time, or a length below the minimum. Fake processes: nothing starts, no GPU used.
"""

from __future__ import annotations

import asyncio

from engine.llm.engines import vllm_fit
from engine.llm.engines.vllm_fit import asked_length, estimated_length, refit, with_length
from tests.unit.llm.engines.test_engine_lifecycle import make, owned_file

REFUSAL = ("ValueError: To serve at least one request with the model's max seq len (8192), (0.88 GiB KV cache is "
           "needed, which is larger than the available KV cache memory (0.76 GiB). Based on the available memory, the "
           "estimated maximum model length is 7104. The KV cache gets what is left\n")


def test_the_estimate_is_read_and_rounded_down(tmp_path):
    log = tmp_path / "vllm.log"
    log.write_text("old start\nestimated maximum model length is 3000\n")
    offset = log.stat().st_size
    with log.open("a") as handle:
        handle.write("loading\n" + REFUSAL)
    assert estimated_length(log, offset) == 6912                    # 7104 rounded down to 256; the old start ignored
    log.write_text("estimated maximum model length is 1900\n")
    assert estimated_length(log, 0) is None                         # below MIN_LEN: not worth serving
    log.write_text("CUDA out of memory\n")
    assert estimated_length(log, 0) is None and estimated_length(tmp_path / "missing.log", 0) is None


def test_the_length_is_replaced_or_added():
    argv = ["vllm", "serve", "m", "--max-model-len", "8192", "--port", "1"]
    assert asked_length(argv) == 8192 and with_length(argv, 6912)[3:5] == ["--max-model-len", "6912"]
    assert with_length(["vllm", "--max_model_len=8192"], 4096) == ["vllm", "--max_model_len=4096"]
    assert with_length(["vllm", "serve"], 4096) == ["vllm", "serve", "--max-model-len", "4096"]
    assert asked_length(["vllm", "serve"]) is None


def test_no_refit_when_the_estimate_is_not_smaller(tmp_path):
    log = tmp_path / "vllm.log"
    log.write_text("estimated maximum model length is 9000\n")
    assert refit(["vllm", "--max-model-len", "8192"], log, 0) is None
    assert refit(["vllm", "--max-model-len", "16384"], log, 0) == (["vllm", "--max-model-len", "8960"], 8960)


def _refusing_host(host, times: int):
    """The first `times` starts write vLLM's refusal and exit; the next ones start."""
    spawn, left = host.spawn, [times]

    def spawned(argv, cwd, log):
        pid = spawn(argv, cwd, log)
        if left[0] > 0:
            left[0] -= 1
            log.write_text("loading\n" + REFUSAL)
            host.procs[pid]["alive"] = False
        return pid
    host.spawn = spawned
    host.group_alive = lambda pgid: False
    return host


def test_a_refused_vllm_starts_once_more_at_the_estimated_length(tmp_path):
    life, host, _, _, _ = make(tmp_path)
    _refusing_host(host, 1)
    outcome = asyncio.run(life.ensure("vllm", "Qwen3-4B"))
    assert outcome.ok and outcome.started and len(host.started) == 2
    first, second = host.started[0][0], host.started[1][0]
    assert first[first.index("--max-model-len") + 1] == "8192"
    assert second[second.index("--max-model-len") + 1] == "6912"
    assert owned_file(tmp_path)["vllm"]["argv"] == second


def test_only_once(tmp_path):
    life, host, _, _, _ = make(tmp_path)
    _refusing_host(host, 2)
    outcome = asyncio.run(life.ensure("vllm", "Qwen3-4B"))
    assert not outcome.ok and "exited at start" in outcome.reason and len(host.started) == 2
    assert owned_file(tmp_path) == {}


def test_another_failure_or_engine_is_not_refitted(tmp_path):
    life, host, _, _, _ = make(tmp_path)
    host.exit_at_start = True                                       # "CUDA out of memory": no estimate
    assert not asyncio.run(life.ensure("vllm", "Qwen3-4B")).ok and len(host.started) == 1
    life, host, _, _, _ = make(tmp_path / "colibri")
    _refusing_host(host, 1)                                         # the same words from colibrì: not vLLM
    assert not asyncio.run(life.ensure("colibri")).ok and len(host.started) == 1


def test_the_module_says_its_limits():
    assert vllm_fit.STEP == 256 and vllm_fit.MIN_LEN == 2048
