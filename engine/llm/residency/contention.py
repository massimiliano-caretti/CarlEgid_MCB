"""
GPU / memory contention diagnosis (hardware- and installation-agnostic).

Used when a model call gets no first token for a while: tells the user WHY it may be slow
(the model is still loading, it is only partly in GPU memory, other programs hold the GPU,
little free RAM) without stopping anything. Every probe is optional: Ollama /api/ps, nvidia-smi
(when present), /proc/meminfo or psutil. Programs that belong to CarlEgid (this process and its
children: llama-server, steering worker, ComfyUI started by it) or to Ollama are not reported.
"""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from engine.core.i18n import msg
from engine.core.platform.os_support import LINUX, current_os, memory_mb, nvidia_smi

logger = logging.getLogger(__name__)

NVIDIA_TIMEOUT_S = 5
OWN_PROCESS_NAMES = ("ollama", "llama-server", "llama_server")
MAX_PROGRAMS = 4

# Runs a command and returns its stdout ("" when it cannot run): replaced by the tests
CommandRunner = Callable[[list[str]], Awaitable[str]]


@dataclass
class GpuProgram:
    pid: int
    name: str
    used_mb: int


@dataclass
class Diagnosis:
    model: str
    seconds: float
    handled_by_ollama: bool = True
    loaded: bool | None = None            # None = unknown (/api/ps not reachable)
    vram_percent: int | None = None       # share of the model in GPU memory
    gpu_total_mb: int | None = None
    gpu_free_mb: int | None = None
    ram_total_mb: int | None = None
    ram_free_mb: int | None = None
    programs: list[GpuProgram] = field(default_factory=list)
    nvidia_smi: bool = False
    # Other models in the same Ollama (another application may be using them: 2026-10-24, another application
    # on qwen3-coder:30b evicted the chat's model at every request while this line said "other programs: none")
    other_models: list[str] = field(default_factory=list)
    # Other processes connected to Ollama (ollama_clients; 17:40 the same day: a judge script's queued requests)
    clients: list[str] = field(default_factory=list)

    @property
    def contended(self) -> bool:
        """Something else really holds the GPU or the same Ollama (a slow prompt alone is not "waiting for the GPU")."""
        return bool(self.programs or self.other_models or self.clients)


async def run_command(args: list[str]) -> str:
    from engine.core.platform.probes import run_quick
    code, out = await run_quick(args, timeout=NVIDIA_TIMEOUT_S)
    return out if code == 0 else ""


def parse_gpu_memory(text: str) -> tuple[int, int] | None:
    """nvidia-smi --query-gpu=memory.total,memory.free --format=csv,noheader,nounits (all GPUs summed)."""
    total = free = 0
    found = False
    for line in text.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            total += int(parts[0])
            free += int(parts[1])
            found = True
    return (total, free) if found else None


def parse_compute_apps(text: str) -> list[GpuProgram]:
    """nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv,noheader,nounits."""
    programs = []
    for line in text.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3 or not parts[0].isdigit():
            continue
        used = parts[-1]
        programs.append(GpuProgram(int(parts[0]), ",".join(parts[1:-1]) or "?", int(used) if used.isdigit() else 0))
    return programs


def read_meminfo(path: str = "/proc/meminfo") -> tuple[int, int] | None:
    """(total MB, available MB) from /proc/meminfo, else psutil, else None."""
    try:
        values = {}
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                name, _, rest = line.partition(":")
                values[name] = int(rest.split()[0]) // 1024
        if "MemTotal" in values:
            return values["MemTotal"], values.get("MemAvailable", values.get("MemFree", 0))
    except (OSError, ValueError, IndexError):
        pass
    try:
        import psutil
        info = psutil.virtual_memory()
        return info.total // 2**20, info.available // 2**20
    except Exception:
        return memory_mb() if current_os() != LINUX else None     # Windows / macOS without psutil: the OS call


def own_pids() -> set[int]:
    """This process and its children (best effort: psutil when available)."""
    pids = {os.getpid()}
    try:
        import psutil
        pids |= {child.pid for child in psutil.Process().children(recursive=True)}
    except Exception as exc:
        logger.debug("Child processes not listed: %s", exc)
    return pids


def foreign_programs(programs: list[GpuProgram], exclude: set[int],
                     other_ollama: dict[int, str] | None = None) -> list[GpuProgram]:
    """The GPU programs that are not CarlEgid's nor its Ollama's; `other_ollama` (pid -> label) are runners of
    ANOTHER Ollama server (ollama_clients.foreign_ollama_runners): named so, they are reported like any program."""
    other_ollama = other_ollama or {}
    kept = []
    for p in programs:
        if p.pid in exclude:
            continue
        if p.pid in other_ollama:
            kept.append(GpuProgram(p.pid, other_ollama[p.pid], p.used_mb))
        elif not any(own in os.path.basename(p.name).lower() for own in OWN_PROCESS_NAMES):
            kept.append(p)
    return sorted(kept, key=lambda p: p.used_mb, reverse=True)


def _model_entry(loaded: list[dict], model: str) -> dict | None:
    for entry in loaded:
        if model in (entry.get("name"), entry.get("model")):
            return entry
    return None


async def diagnose(ollama, model: str, seconds: float, runner: CommandRunner = run_command,
                   exclude_pids: set[int] | None = None, meminfo_path: str = "/proc/meminfo") -> Diagnosis:
    """Collects what can be known about why `model` has not answered yet (every probe may fail)."""
    result = Diagnosis(model=model, seconds=seconds)
    backends_for = getattr(ollama, "_backends_for", None)
    try:
        result.handled_by_ollama = not (backends_for and backends_for(model, []))
    except Exception as exc:
        logger.debug("Backend of the model not determined: %s", exc)
    loaded_models = getattr(ollama, "loaded_models", None)
    if result.handled_by_ollama and loaded_models:
        try:
            running = await loaded_models(max_age=0)
            entry = _model_entry(running, model)
            result.loaded = entry is not None
            result.other_models = [str(e.get("name") or e.get("model")) for e in running or []
                                   if e is not entry and (e.get("name") or e.get("model"))]
            from engine.llm.residency.ollama_clients import foreign_requests
            result.clients = [f"{c.name} (pid {c.pid})" for c in await asyncio.to_thread(
                foreign_requests, getattr(ollama, "_base_url", "")) or []]
            if entry and entry.get("size"):
                result.vram_percent = int(round(100 * (entry.get("size_vram") or 0) / entry["size"]))
        except Exception as exc:
            logger.debug("Contention: /api/ps not available: %s", exc)
    memory = parse_gpu_memory(await runner([nvidia_smi(), "--query-gpu=memory.total,memory.free",
                                            "--format=csv,noheader,nounits"]))
    if memory:
        result.nvidia_smi = True
        result.gpu_total_mb, result.gpu_free_mb = memory
        apps = parse_compute_apps(await runner([nvidia_smi(), "--query-compute-apps=pid,process_name,used_memory",
                                                "--format=csv,noheader,nounits"]))
        named_ollama = [p.pid for p in apps
                        if any(own in os.path.basename(p.name).lower() for own in OWN_PROCESS_NAMES)]
        other_ollama = {}
        if named_ollama:
            from engine.llm.residency.ollama_clients import foreign_ollama_runners
            other_ollama = await asyncio.to_thread(foreign_ollama_runners, getattr(ollama, "_base_url", "") or "",
                                                   named_ollama)
        result.programs = foreign_programs(apps, own_pids() if exclude_pids is None else exclude_pids, other_ollama)
    ram = read_meminfo(meminfo_path)
    if ram:
        result.ram_total_mb, result.ram_free_mb = ram
    return result


def describe_programs(diagnosis: Diagnosis) -> str:
    asking = f"; also asking Ollama now: {', '.join(diagnosis.clients[:MAX_PROGRAMS])}" if diagnosis.clients else ""
    return _gpu_programs(diagnosis) + asking


def _gpu_programs(diagnosis: Diagnosis) -> str:
    if not diagnosis.nvidia_smi:
        return "unknown (nvidia-smi not available)" + (f"; Ollama also holds {', '.join(diagnosis.other_models)}"
                                                         if diagnosis.other_models else "")
    if not diagnosis.programs:
        return f"none; Ollama also holds {', '.join(diagnosis.other_models)}" if diagnosis.other_models else "none"
    shown = [_program_label(p) for p in diagnosis.programs[:MAX_PROGRAMS]]
    more = len(diagnosis.programs) - MAX_PROGRAMS
    return ", ".join(shown) + (f", +{more}" if more > 0 else "")


def _program_label(program: GpuProgram) -> str:
    if program.name.endswith(")"):                    # already labelled: "another Ollama server (port N, pid P)"
        return f"{program.name[:-1]}, {program.used_mb} MB)"
    return f"{os.path.basename(program.name)} (pid {program.pid}, {program.used_mb} MB)"


def describe(diagnosis: Diagnosis) -> str:
    """Status line for the user (localizable)."""
    params = dict(
        model=diagnosis.model, seconds=int(diagnosis.seconds), programs=describe_programs(diagnosis),
        gpu_free=f"{diagnosis.gpu_free_mb} MB / {diagnosis.gpu_total_mb} MB" if diagnosis.gpu_total_mb else "unknown",
        ram_free=f"{diagnosis.ram_free_mb} MB / {diagnosis.ram_total_mb} MB" if diagnosis.ram_total_mb else "unknown",
        contended=diagnosis.contended,       # not in the text: tells the activity line which phase this is
    )
    if diagnosis.handled_by_ollama and diagnosis.loaded is False:
        return msg("{model} has not answered for {seconds} s: the model is still loading or is not loaded. "
                   "GPU memory used by other programs: {programs}. Free GPU memory: {gpu_free}; free RAM: {ram_free}. "
                   "Still waiting (nothing is stopped).", **params)
    if diagnosis.vram_percent is not None and diagnosis.vram_percent < 100:
        return msg("{model} has not answered for {seconds} s: only {percent}% of the model is in GPU memory, the rest "
                   "runs on the CPU. GPU memory used by other programs: {programs}. Free GPU memory: {gpu_free}; "
                   "free RAM: {ram_free}. Still waiting (nothing is stopped).", percent=diagnosis.vram_percent, **params)
    return msg("{model} has not answered for {seconds} s. GPU memory used by other programs: {programs}. "
               "Free GPU memory: {gpu_free}; free RAM: {ram_free}. Still waiting (nothing is stopped).", **params)
