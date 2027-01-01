"""
llama-server left behind by an earlier engine (measured 2026-12-17: 6.5 GB of the GPU held for 27 hours, every turn of a
local MoE model failing with a TypeError): the server dies with its engine, the leftovers of THIS data folder are
found (never another program's server), and a local MoE model that does not fit says so clearly.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

from engine.core.settings import LlamaCppSettings
from engine.llm.backends.llamacpp import orphans
from engine.llm.backends.llamacpp import server_lifecycle
from engine.llm.backends.llamacpp.profile import ModelProfile


def fake_proc(root: Path, pid: int, name: str, ppid: int, argv: list[str]) -> None:
    folder = root / str(pid)
    folder.mkdir(parents=True)
    (folder / "comm").write_text(name + "\n")
    (folder / "stat").write_text(f"{pid} ({name}) S {ppid} 1 1 0 -1\n")
    (folder / "cmdline").write_bytes(b"\0".join(part.encode() for part in argv) + b"\0")


def test_only_the_orphans_of_this_data_folder_are_found(tmp_path):
    proc, slots, other = tmp_path / "proc", tmp_path / "my data" / "llamacpp_slots", tmp_path / "other" / "slots"
    slots.mkdir(parents=True)
    other.mkdir(parents=True)
    fake_proc(proc, 1, "systemd", 0, ["/sbin/init"])
    fake_proc(proc, 3244, "systemd", 1, ["/usr/lib/systemd/systemd", "--user"])
    fake_proc(proc, 500, "python", 3244, ["python", "-m", "engine.main"])
    server = ["llama-server", "-m", "m.gguf", "--slot-save-path"]
    fake_proc(proc, 10, "llama-server", 3244, [*server, str(slots)])          # orphan of this install: found
    fake_proc(proc, 11, "llama-server", 1, [*server, str(slots)])             # adopted by init: found
    fake_proc(proc, 12, "llama-server", 500, [*server, str(slots)])           # its engine is alive: kept
    fake_proc(proc, 13, "llama-server", 3244, [*server, str(other)])          # another install's: kept
    fake_proc(proc, 14, "llama-server", 3244, ["llama-server", "-m", "m.gguf"])   # another program's: kept
    fake_proc(proc, 15, "bash", 3244, ["bash", "--slot-save-path", str(slots)])   # not a llama-server: kept
    assert sorted(orphans.find(slots, proc)) == [10, 11]


@pytest.mark.skipif(not shutil.which("setpriv"), reason="util-linux setpriv is not installed")
def test_the_server_dies_with_its_engine_even_on_sigkill(tmp_path):
    marker = tmp_path / "child.pid"
    child = (f"import os, time; open({str(marker)!r}, 'w').write(str(os.getpid())); time.sleep(60)")
    engine = ("import subprocess, sys, time\n"
              "from engine.llm.backends.llamacpp.orphans import with_parent_death\n"
              f"subprocess.Popen(with_parent_death([sys.executable, '-c', {child!r}]), start_new_session=True)\n"
              "time.sleep(60)\n")
    parent = subprocess.Popen([sys.executable, "-c", engine], cwd=Path(__file__).resolve().parents[4])
    try:
        for _ in range(100):
            if marker.exists() and marker.read_text():
                break
            time.sleep(0.1)
        pid = int(marker.read_text())
        parent.send_signal(signal.SIGKILL)
        parent.wait()
        for _ in range(50):
            if not Path(f"/proc/{pid}").exists() or "zombie" in Path(f"/proc/{pid}/status").read_text().lower():
                break
            time.sleep(0.1)
        state = Path(f"/proc/{pid}/status").read_text() if Path(f"/proc/{pid}").exists() else ""
        assert not state or "zombie" in state.lower()
    finally:
        if parent.poll() is None:
            parent.kill()
        if marker.exists() and marker.read_text():
            try:
                os.kill(int(marker.read_text()), signal.SIGKILL)
            except OSError:
                pass


def test_without_setpriv_the_command_is_unchanged(monkeypatch):
    monkeypatch.setattr(orphans.shutil, "which", lambda name: None)
    assert orphans.with_parent_death(["llama-server", "-m", "x"]) == ["llama-server", "-m", "x"]


def test_a_local_moe_model_that_does_not_fit_says_why(tmp_path, monkeypatch):
    from engine.llm.residency.memory_planner import GpuMemory
    from engine.llm.backends import llamacpp as lb
    from engine.llm.residency.gpu_coordinator import GpuCoordinator

    gguf = tmp_path / "moe.gguf"
    gguf.write_bytes(b"GGUF")
    binary = tmp_path / "llama-server"
    binary.write_text("#!/bin/sh\nexit 1\n")
    binary.chmod(0o755)

    class StubOllama:
        gpu, dispatch, contexts = GpuCoordinator(), None, {}

        async def show_model(self, model):
            raise RuntimeError("not in Ollama")

        async def list_running(self):
            return []

        def note_model_context(self, name, tokens):
            pass

    async def probe():
        return GpuMemory(8192, 7700, 492, True)
    settings = replace(LlamaCppSettings(), binary=str(binary), local_models={"moe-local": {"gguf": str(gguf)}})
    backend = lb.LlamaCppBackend(settings, StubOllama(), tmp_path / "data", default_context=4096, gpu_probe=probe,
                                 which=lambda name: None)
    profile = ModelProfile(name="moe-local", gguf_path=str(gguf), architecture="qwen3moe", expert_count=128,
                           block_count=48, expert_bytes=[100 << 20] * 48)

    async def profile_of(model):
        return profile
    monkeypatch.setattr(backend, "profile", profile_of)
    monkeypatch.setattr(server_lifecycle, "plan_cpu_moe", lambda *args, **kwargs: None)
    monkeypatch.setattr(orphans, "reap", lambda slot_dir: [])
    with pytest.raises(lb.common.LocalModelUnavailable) as error:
        asyncio.run(backend.chat("moe-local", [{"role": "user", "content": "hi"}]))
    assert "do not fit in the free GPU memory (492 MB free)" in str(error.value)
    assert "TypeError" not in str(error.value)
