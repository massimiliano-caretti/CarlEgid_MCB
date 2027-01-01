"""
Machine state and identity of a coding-benchmark run (scripts/bench/run_coding_bench.py, shared with
scripts/eval/run_eval.py): engine URL, GPU snapshot and other GPU jobs, harness version, model identity, learning counts,
resource sampling.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

import httpx
import yaml


PROJECT_DIR = Path(__file__).resolve().parents[2]


# GPU processes that belong to the inference stack itself (matched on the process name / command line).
EXPECTED_GPU_PROCESSES = ("ollama", "llama-server", "llama_server", "comfyui")
BUSY_GPU_MIN_MB = 100          # smaller GPU processes (desktop apps with a CUDA context) do not count as busy


def _settings_file() -> Path:
    """config/settings.yaml, or the file named by CARLEGID_CONFIG (a staging engine)."""
    return Path(os.environ.get("CARLEGID_CONFIG") or PROJECT_DIR / "config" / "settings.yaml")


def engine_url() -> str:
    server = yaml.safe_load(_settings_file().read_text())["server"]
    local = _settings_file().with_name("settings.local.yaml")     # the owner's overlay wins (lan_access, https)
    if local.is_file():
        server = {**server, **((yaml.safe_load(local.read_text()) or {}).get("server") or {})}
    scheme = "https" if server.get("lan_access") and server.get("https", True) else "http"
    return f"{scheme}://127.0.0.1:{server['engine_port']}"


def _nvidia_smi_query(nvidia_smi: str, query: str, kind: str) -> list[list[str]] | None:
    """Rows of `nvidia-smi --query-<kind>=<query>` (None when nvidia-smi is missing or fails)."""
    try:
        result = subprocess.run([nvidia_smi, f"--query-{kind}={query}", "--format=csv,noheader,nounits"],
                                capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return [[cell.strip() for cell in line.split(",")] for line in result.stdout.splitlines() if line.strip()]


def _int_or_none(value: str) -> int | None:
    try:
        return int(float(value))
    except ValueError:
        return None


def _process_command(pid: int | None) -> str:
    """Full command line of a process (Linux /proc), "" when not readable."""
    if not pid:
        return ""
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return ""
    return raw.replace(b"\0", b" ").decode("utf-8", "replace").strip()[:300]


def gpu_snapshot(nvidia_smi: str | None = None) -> dict:
    """GPUs (free/total VRAM, utilisation) and GPU compute processes; {"available": False} without nvidia-smi."""
    nvidia_smi = nvidia_smi or os.environ.get("CARLEGID_NVIDIA_SMI") or shutil.which("nvidia-smi")
    if not nvidia_smi:
        return {"available": False, "gpus": [], "processes": []}
    gpus = _nvidia_smi_query(nvidia_smi, "index,name,memory.total,memory.free,utilization.gpu", "gpu")
    if gpus is None:
        return {"available": False, "gpus": [], "processes": []}
    processes = _nvidia_smi_query(nvidia_smi, "pid,process_name,used_memory", "compute-apps") or []
    return {
        "available": True,
        "gpus": [{"index": row[0], "name": row[1] if len(row) > 1 else "",
                  "memory_total_mb": _int_or_none(row[2]) if len(row) > 2 else None,
                  "memory_free_mb": _int_or_none(row[3]) if len(row) > 3 else None,
                  "utilization_pct": _int_or_none(row[4]) if len(row) > 4 else None} for row in gpus],
        "processes": [{"pid": _int_or_none(row[0]), "name": row[1] if len(row) > 1 else "",
                       "used_memory_mb": _int_or_none(row[2]) if len(row) > 2 else None,
                       "command": _process_command(_int_or_none(row[0]))} for row in processes if row and row[0]],
    }


def other_gpu_processes(snapshot: dict, expected: tuple[str, ...] = EXPECTED_GPU_PROCESSES,
                        min_mb: int = BUSY_GPU_MIN_MB) -> list[dict]:
    """GPU compute processes that are not part of the inference stack (Ollama, llama-server, ComfyUI).

    Processes using less than min_mb of VRAM (a desktop app holding a CUDA context) are ignored;
    a process whose memory nvidia-smi cannot report ("[N/A]") always counts.
    """
    others = []
    for process in snapshot.get("processes", []):
        text = f"{process.get('name', '')} {process.get('command', '')}".lower()
        if any(name.lower() in text for name in expected):
            continue
        used = process.get("used_memory_mb")
        if used is not None and used < min_mb:
            continue
        others.append(process)
    return others


def _ollama_loaded(ollama_url: str | None) -> list[dict] | None:
    """Models loaded in Ollama (GET /api/ps), None when not asked or not reachable."""
    if not ollama_url:
        return None
    try:
        models = httpx.get(f"{ollama_url.rstrip('/')}/api/ps", timeout=5).json().get("models", [])
    except (httpx.HTTPError, ValueError):
        return None
    return [{"name": m.get("name"), "size_mb": (m.get("size") or 0) // 2**20,
             "vram_mb": (m.get("size_vram") or 0) // 2**20, "context": m.get("context_length")} for m in models]


def environment_facts(nvidia_smi: str | None = None, ollama_url: str | None = None,
                      expected: tuple[str, ...] = EXPECTED_GPU_PROCESSES) -> dict:
    """Snapshot of the machine state: GPU, other GPU jobs, load average, loaded models."""
    try:
        load = [round(x, 2) for x in os.getloadavg()]
    except OSError:
        load = None
    gpu = gpu_snapshot(nvidia_smi)
    others = other_gpu_processes(gpu, expected)
    return {
        "time": datetime.now().isoformat(timespec="seconds"),
        "host": socket.gethostname(),
        "cpu_count": os.cpu_count(),
        "load_avg": load,
        "gpu_available": gpu["available"],
        "gpus": gpu["gpus"],
        "gpu_free_mb": [g.get("memory_free_mb") for g in gpu["gpus"]],
        "gpu_processes": gpu["processes"],
        "other_gpu_processes": others,
        "gpu_busy": bool(others),
        "ollama_loaded": _ollama_loaded(ollama_url),
    }


def _digest_files(files: list[Path], root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(files):
        try:
            data = path.read_bytes()
        except OSError:
            continue
        digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0" + data + b"\0")
    return digest.hexdigest()[:16]


def harness_version(project_dir: Path | None = None, settings_file: Path | None = None) -> dict:
    """
    What produced a result: hashes of engine/**/*.py, the settings file, config/instruction_packs and the
    system-prompt template (engine/agents/prompts/prompts.py), the combined hash, and the git commit (None outside git).
    """
    root = project_dir or PROJECT_DIR
    engine_files = [p for p in (root / "engine").rglob("*.py") if "__pycache__" not in p.parts]
    packs = [p for p in (root / "config" / "instruction_packs").rglob("*") if p.is_file()]
    settings = settings_file or _settings_file()
    parts = {"engine": _digest_files(engine_files, root),
             "settings": _digest_files([settings], settings.parent) if settings.is_file() else None,
             "instruction_packs": _digest_files(packs, root),
             "system_prompt": _digest_files([root / "engine" / "agents" / "prompts" / "prompts.py"], root)}
    combined = hashlib.sha256(json.dumps(parts, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    commit = None
    if (root / ".git").exists():
        try:
            done = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10)
            commit = done.stdout.strip() or None if done.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            commit = None
    return {"hash": combined, **parts, "git_commit": commit}


def ollama_facts(ollama_url: str | None, model: str | None, cache: dict | None = None) -> dict:
    """Ollama version and the digest of `model` (GET /api/version, /api/tags); None values when unknown."""
    facts = {"ollama_version": None, "model_digest": None}
    if not ollama_url:
        return facts
    cache = cache if cache is not None else {}
    base = ollama_url.rstrip("/")
    if "version" not in cache:
        try:
            cache["version"] = httpx.get(f"{base}/api/version", timeout=5).json().get("version")
        except (httpx.HTTPError, ValueError, AttributeError):
            cache["version"] = None
    if "tags" not in cache:
        try:
            cache["tags"] = {m.get("name"): m.get("digest") for m in httpx.get(f"{base}/api/tags", timeout=5).json().get("models", [])}
        except (httpx.HTTPError, ValueError, AttributeError):
            cache["tags"] = {}
    facts["ollama_version"] = cache["version"]
    if model:
        tags = cache["tags"]
        facts["model_digest"] = tags.get(model) or tags.get(f"{model}:latest")
    return facts


def learning_counts(client: httpx.Client, base: str) -> dict | None:
    """Lessons, skills and feedback rules the engine has learned (GET /api/learning/counts); None if unavailable."""
    try:
        response = client.get(f"{base}/api/learning/counts", timeout=30)
        return response.json() if response.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None


def busy_gpu_warning(facts: dict) -> str:
    """Warning text when other GPU compute processes exist ("" otherwise)."""
    others = facts.get("other_gpu_processes") or []
    if not others:
        return ""
    lines = [f"WARNING: {len(others)} other GPU compute process(es) are running; timings would be contaminated:"]
    for process in others:
        memory = f"{process['used_memory_mb']} MB" if process.get("used_memory_mb") is not None else "? MB"
        lines.append(f"  pid {process.get('pid')}  {memory}  {process.get('command') or process.get('name')}")
    lines.append("Wait for them to finish or pass --allow-busy-gpu to run anyway (the run is marked gpu_busy).")
    return "\n".join(lines)


def check_gpu_free(facts: dict, allow_busy: bool) -> bool:
    """Prints the busy-GPU warning; False when the run must not start."""
    warning = busy_gpu_warning(facts)
    if warning:
        print(warning, file=sys.stderr, flush=True)
        return allow_busy
    return True


class ResourceSampler:
    """Peak RAM and VRAM used on the machine while a task runs (sampled every few seconds, best effort)."""

    def __init__(self, interval_s: float = 2.0, nvidia_smi: str | None = None):
        self.interval_s = interval_s
        self.nvidia_smi = nvidia_smi if nvidia_smi is not None else shutil.which("nvidia-smi")
        self.peak_ram_mb: int | None = None
        self.peak_vram_mb: int | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def sample(self) -> None:
        try:
            info = Path("/proc/meminfo").read_text(encoding="utf-8")
            total = int(re.search(r"MemTotal:\s+(\d+)", info).group(1)) // 1024
            available = int(re.search(r"MemAvailable:\s+(\d+)", info).group(1)) // 1024
            self.peak_ram_mb = max(self.peak_ram_mb or 0, total - available)
        except (OSError, AttributeError, ValueError):
            pass
        if self.nvidia_smi:
            rows = _nvidia_smi_query(self.nvidia_smi, "memory.used", "gpu") or []
            used = sum(_int_or_none(row[0]) or 0 for row in rows if row)
            if used:
                self.peak_vram_mb = max(self.peak_vram_mb or 0, used)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.sample()
            self._stop.wait(self.interval_s)

    def start(self) -> "ResourceSampler":
        self.sample()
        self._thread = threading.Thread(target=self._loop, name="bench-resources", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> tuple[int | None, int | None]:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self.sample()
        return self.peak_ram_mb, self.peak_vram_mb


def _ollama_url() -> str | None:
    try:
        return yaml.safe_load(_settings_file().read_text())["ollama"]["base_url"]
    except (OSError, KeyError, TypeError):
        return None
