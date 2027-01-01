"""Review r10b (engine/llm): Ollama switch process matching, model card / task table robustness, catalogue fit."""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from types import SimpleNamespace

from engine.llm.catalogue import model_card, model_catalogue
from engine.llm.residency import ollama_power
from engine.llm.catalogue.model_tasks import TaskStatsStore


def test_only_ollama_servers_are_stopped_or_decide_the_management():
    assert ollama_power._is_server("ollama", ["/usr/local/bin/ollama", "serve"])
    assert ollama_power._is_server("ollama", ["/snap/ollama/105/bin/ollama", "serve"])
    assert ollama_power._is_server("", ["ollama", "SERVE"])
    # A user's terminal commands are not the server: OFF must never kill a download or a chat session
    assert not ollama_power._is_server("ollama", ["ollama", "pull", "qwen3:8b"])
    assert not ollama_power._is_server("ollama", ["ollama", "run", "serve-model"])
    assert not ollama_power._is_server("ollama", ["ollama", "runner", "--model", "x"])
    assert not ollama_power._is_server("python", ["python", "observe.py", "serve"])


def test_stop_terminates_only_the_users_server(monkeypatch):
    class Proc:
        def __init__(self, cmdline):
            self.info = {"name": "ollama", "cmdline": cmdline, "username": "me", "exe": "/usr/bin/ollama"}
            self.terminated = False

        def username(self):
            return "me"

        def terminate(self):
            self.terminated = True

    server, pull = Proc(["ollama", "serve"]), Proc(["ollama", "pull", "big-model"])
    monkeypatch.setitem(sys.modules, "psutil", SimpleNamespace(process_iter=lambda attrs=None: [pull, server]))
    monkeypatch.setattr(ollama_power.platform, "system", lambda: "Linux")
    monkeypatch.setattr(ollama_power, "_user", lambda: "me")
    assert ollama_power.management() == "user"                  # decided by the server, not by `ollama pull`
    power = ollama_power.OllamaPower(SimpleNamespace())
    stopped, _ = power._stop_server()
    assert stopped and server.terminated and not pull.terminated


def test_switch_status_reads_the_management_off_the_event_loop(monkeypatch):
    threads = []
    monkeypatch.setattr(ollama_power, "management", lambda: threads.append(threading.get_ident()) or "none")

    class Ollama:
        async def is_available(self):
            return False

    async def go():
        state = await ollama_power.OllamaPower(SimpleNamespace(ollama=Ollama())).status()
        return state, threading.get_ident()

    state, loop_thread = asyncio.run(go())
    assert state["management"] == "none" and threads and threads[0] != loop_thread


def test_task_table_survives_a_malformed_file(tmp_path):
    path = tmp_path / "model_tasks.json"
    path.write_text(json.dumps({"entries": {"a|m": "broken", "b|m": {"model": "b"},
                                            "c|m": {"model": "c", "machine": "m", "kinds": {"chat": {"ok": 2}}}}}))
    store = TaskStatsStore(path)
    store.record("a", "m", "chat", True)                        # an entry of the wrong shape is started again
    store.record("b", "m", "coding", False)
    assert store.table("a", "m")["kinds"]["chat"]["ok"] == 1
    assert store.table("b", "m")["kinds"]["coding"]["failed"] == 1
    assert store.table("c", "m")["kinds"]["chat"]["ok"] == 2
    path.write_text(json.dumps({"entries": ["not", "a", "dict"]}))
    assert TaskStatsStore(path).table("a", "m")["kinds"]["chat"]["turns"] == 0


def test_model_card_skips_rows_of_the_wrong_shape(tmp_path):
    bench = tmp_path / "bench"
    bench.mkdir()
    rows = ["3", "[1, 2]", "not json",
            json.dumps({"model": "m", "run": "r1", "passed": True, "category": "v1"}),
            json.dumps({"model": "m", "run": "r1", "passed": False, "category": "v1"})]
    (bench / "results.jsonl").write_text("\n".join(rows), encoding="utf-8")
    result = model_card._coding_bench(tmp_path, "m")
    assert result["tasks"] == 2 and result["pass_rate"] == 0.5
    evals = tmp_path / "eval"
    evals.mkdir()
    (evals / "eval_2.json").write_text("[1, 2, 3]", encoding="utf-8")                  # newest, wrong shape
    (evals / "eval_1.json").write_text(json.dumps({"summary": ["x", {"model": "m", "total": 4, "passed": 3}]}),
                                       encoding="utf-8")
    assert model_card._eval(tmp_path, "m")["pass_rate"] == 0.75


def test_a_gpu_smaller_than_the_reserve_does_not_shrink_the_ram():
    model = next(m for m in model_catalogue.CATALOGUE if m.name == "qwen3:8b")
    machine = model_catalogue.Machine(gpu_total_mb=500, gpu_available=True, ram_total_mb=8000)
    result = model_catalogue.fit(model, machine, vram_reserve_mb=2500, ram_reserve_mb=2000, floor=4096)
    # 5.2 GB of weights fit the 6000 MB of RAM left: it runs on the CPU, it is not "too big"
    assert result["verdict"] == "cpu"
