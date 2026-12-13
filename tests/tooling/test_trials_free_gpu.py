"""
Before a GPU trial the runner unloads what Ollama holds (scripts/trials/supervise.py free_ollama_gpu), and every trial
copy of CarlEgid is told not to wait for other programs on the same Ollama (residency.external_wait_s=0).
Live 2026-12-12: another application's model kept 4.5 GB of the card and its idle connections made the screens wait.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "trials"))

import run_all  # noqa: E402
import supervise  # noqa: E402
import trial_staging  # noqa: E402


def test_every_loaded_model_is_unloaded_and_named():
    calls, lines = [], []

    def call(path, body=None):
        calls.append((path, body))
        return {"models": [{"name": "qwen3.5:4b"}, {"model": "bge-m3:latest"}]} if path == "/api/ps" else {}

    assert supervise.free_ollama_gpu(lines.append, call) == ["qwen3.5:4b", "bge-m3:latest"]
    assert calls[1:] == [("/api/generate", {"model": "qwen3.5:4b", "keep_alive": 0}),
                         ("/api/generate", {"model": "bge-m3:latest", "keep_alive": 0})]
    assert "qwen3.5:4b" in lines[0]


def test_ollama_not_reachable_is_not_an_error():
    def call(path, body=None):
        raise OSError("connection refused")

    assert supervise.free_ollama_gpu(print, call) == []


def test_trial_copies_never_wait_for_another_program():
    assert "residency.external_wait_s=0" in trial_staging.BENCH_SETS
    assert "residency.external_wait_s=0" in run_all.STAGING_SETS
    assert "residency.external_wait_s=0" in (ROOT / "scripts" / "trials" / "trial_proof_live.py").read_text()


def test_the_supervisor_frees_the_gpu_before_waiting():
    freed = []
    sup = supervise.Supervisor(supervise.Budget(60), detector=lambda: "", free=lambda log: freed.append(1))
    assert sup.wait_free() == 0.0 and freed == [1]
    assert supervise.Supervisor(supervise.Budget(60), detector=lambda: "").wait_free() == 0.0
