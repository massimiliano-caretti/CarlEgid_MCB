"""
DESK-12: what an extra role model costs, for desktop_roles_bench.py: its RAM, its VRAM and its load time, measured
where the model lives (role_gate.py admits a model only with all three).

  fake       declared (--fake-ram-mb, --fake-vram-mb, --fake-load-ms: 0 by default)
  ollama     loaded by the warm-up question (num_gpu 0: the CPU); Ollama's own /api/ps says its RAM and VRAM and the
             answer its load_duration
  started    --gguf: the bench starts a CPU-only llama-server itself (RSN-10's server_command: -ngl 0, loopback, half
             the cores at most), measures start -> /health 200, its resident memory and its VRAM by process, and stops
             it at the end (only the process it started)
  running    a llama-server / vLLM / Strata already running: --server-pid (its RAM and VRAM by process) and
             --server-load-ms (its load time, known from its start); without them the costs stay unmeasured (None)
             and the gate refuses the record ("does not measure ...")
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import time
from pathlib import Path

WARM_UP = {"action": "click", "target": {"name": "warm-up"}}


def rss_mb(pid: int) -> float | None:
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024, 1)
    except (OSError, ValueError):
        return None
    return None


def vram_mb(pid: int) -> float:
    """The VRAM this process holds (0 without nvidia-smi or when it holds none)."""
    if not shutil.which("nvidia-smi"):
        return 0.0
    try:
        done = subprocess.run(["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return 0.0
    total = 0.0
    for line in done.stdout.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) == 2 and parts[0] == str(pid):
            try:
                total += float(parts[1])
            except ValueError:
                pass
    return total


async def measure(client, fake: dict, server: dict | None = None) -> dict:
    """The model's costs (a dict of ram_mb, vram_mb, load_ms; None = not measured)."""
    found = await client.ask("risk", WARM_UP)
    runtime = client.runtime
    if runtime.kind == "fake":
        return dict(fake)
    if server and server.get("pid"):
        return {"ram_mb": rss_mb(server["pid"]), "vram_mb": vram_mb(server["pid"]), "load_ms": server.get("load_ms")}
    if runtime.kind != "ollama":
        return {"ram_mb": None, "vram_mb": None, "load_ms": None}
    from engine.core.platform.http_client import LOCAL, make_client

    costs = {"ram_mb": None, "vram_mb": None,
             "load_ms": round(found.load_ms, 1) if found.load_ms is not None else None}
    async with make_client(LOCAL, timeout=10) as http:
        listed = (await http.get(runtime.url + "/api/ps")).json().get("models") or []
    for item in listed:
        if runtime.model in (item.get("name"), item.get("model")):
            costs["vram_mb"] = round(item.get("size_vram", 0) / 2**20, 1)
            costs["ram_mb"] = round((item.get("size", 0) - item.get("size_vram", 0)) / 2**20, 1)
    return costs


class Server:
    """A CPU-only llama-server the bench starts for --gguf, measured and stopped by it."""

    def __init__(self, binary: str, gguf: str, port: int, threads: int):
        from engine.agents.reasoning.assistant import server_command

        self.command = server_command(binary, gguf, port, threads)
        self.url = f"http://127.0.0.1:{port}"
        self.model = Path(gguf).stem
        self.process: subprocess.Popen | None = None
        self.info: dict = {}

    async def start(self, timeout_s: float = 300.0) -> dict:
        from engine.core.platform.http_client import LOCAL, make_client

        began = time.monotonic()
        self.process = subprocess.Popen(self.command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        start_new_session=True)
        async with make_client(LOCAL, timeout=5) as http:
            while time.monotonic() - began < timeout_s:
                if self.process.poll() is not None:
                    raise SystemExit(f"llama-server ended at its start: {' '.join(self.command)}")
                try:
                    if (await http.get(self.url + "/health")).status_code == 200:
                        break
                except Exception:
                    pass
                await asyncio.sleep(0.2)
            else:
                self.stop()
                raise SystemExit(f"llama-server did not answer /health within {timeout_s:g} s")
        self.info = {"pid": self.process.pid, "load_ms": round((time.monotonic() - began) * 1000, 1)}
        return self.info

    def stop(self) -> None:
        process = self.process
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
        self.process = None


def threads_default() -> int:
    return max(1, (os.cpu_count() or 2) // 4)


__all__ = ["Server", "measure", "rss_mb", "threads_default", "vram_mb"]
