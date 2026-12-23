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


class _Client:
    def __init__(self, pid, name):
        self.pid, self.name = pid, name


def test_another_program_asking_ollama_pauses_a_trial():
    # live 2026-12-23: another application's 35B model kept Ollama busy and PERF-1c's turns failed at 300 s
    reason = supervise.foreign_ollama_reason(lambda: [_Client(41, "bench.axis_dedupe"), _Client(42, "judge.py")])
    assert reason == "bench.axis_dedupe (pid 41) is asking Ollama something (and 1 more)"


def test_quiet_ollama_and_container_relays_do_not_pause():
    assert supervise.foreign_ollama_reason(lambda: []) == ""
    relays = [_Client(7, name) for name in ("pasta", "slirp4netns", "rootlessport", "docker-proxy", "conmon")]
    assert supervise.foreign_ollama_reason(lambda: relays) == ""        # the trials' own containers go through them


def test_the_staging_engines_are_the_trials_own(monkeypatch):
    import live_chat_guard

    monkeypatch.setattr(live_chat_guard, "port_owners", lambda ports: {10, 11} if tuple(ports) == (8783, 8784, 8785)
                        else set())
    monkeypatch.setattr(live_chat_guard, "_foreign_requests", lambda url: [_Client(10, "python"), _Client(12, "x")])
    assert supervise.foreign_ollama_reason() == "x (pid 12) is asking Ollama something"
    monkeypatch.setattr(live_chat_guard, "_foreign_requests", lambda url: None)     # cannot be told: no pause
    assert supervise.foreign_ollama_reason() == ""
