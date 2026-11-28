"""
What a benchmark result was measured ON, shared by every suite (To-do list 3, M1): the coding bench, the RAG bench,
the capability eval and the browser bench record it with their results, and scripts/release/release_gate.py reads it.

  hardware_fingerprint()   CPU model and threads, RAM, GPUs (name + memory), architecture -> a short id. Two results
                           with different ids come from different machines: their times, RAM and VRAM cannot be
                           compared, so the comparison is refused (fingerprint_problem).
  model_digests()          the Ollama digest of each model used (the same name can be another model after a pull).
  secret_hits_in_diff()    secrets added by a diff (engine/coding/verification/security/secret_scan.py rules).

Nothing here depends on one particular computer: the fingerprint is DESCRIBED from the machine it runs on.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

import httpx

PROJECT_DIR = Path(__file__).resolve().parents[2]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))


def _cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines():
            if line.lower().startswith("model name"):
                return " ".join(line.split(":", 1)[1].split())
    except OSError:
        pass
    return platform.processor() or platform.machine()


def _ram_gb() -> int | None:
    try:
        info = Path("/proc/meminfo").read_text(encoding="utf-8")
        return round(int(re.search(r"MemTotal:\s+(\d+)", info).group(1)) / 1024 / 1024)
    except (OSError, AttributeError, ValueError):
        pass
    try:
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3)
    except (ValueError, OSError, AttributeError):
        return None


def _gpus(nvidia_smi: str | None) -> list[dict]:
    if not nvidia_smi:
        return []
    try:
        done = subprocess.run([nvidia_smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return []
    gpus = []
    for line in done.stdout.splitlines() if done.returncode == 0 else []:
        name, _, memory = line.rpartition(",")
        try:
            gpus.append({"name": name.strip(), "memory_mb": int(memory.strip())})
        except ValueError:
            continue
    return gpus


def _amd_gpus(which=shutil.which, run=subprocess.run) -> list[dict]:
    """AMD GPUs through rocm-smi (JSON: product name and VRAM total); [] without it or on failure."""
    smi = which("rocm-smi")
    if not smi:
        return []
    try:
        done = run([smi, "--showproductname", "--showmeminfo", "vram", "--json"], capture_output=True, text=True,
                   timeout=15)
        cards = json.loads(done.stdout) if done.returncode == 0 else {}
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    gpus = []
    for card in (cards.values() if isinstance(cards, dict) else []):
        if not isinstance(card, dict):
            continue
        name = card.get("Card series") or card.get("Card SKU") or card.get("Card model") or "AMD GPU"
        total = next((v for k, v in card.items() if "VRAM Total Memory" in k), None)
        try:
            gpus.append({"name": str(name), "memory_mb": int(int(total) / 2 ** 20) if total else None})
        except (TypeError, ValueError):
            gpus.append({"name": str(name), "memory_mb": None})
    return gpus


def accelerator(gpus: list[dict], amd: list[dict], system: str, machine: str) -> tuple[str, list[dict]]:
    """
    (kind, devices) backend-neutral (P2-10): nvidia (nvidia-smi), amd (rocm-smi), apple-unified (Apple Silicon: the
    GPU shares the RAM), none (CPU only). The bench reports it; the id of an NVIDIA machine is unchanged.
    """
    if gpus:
        return "nvidia", gpus
    if amd:
        return "amd", amd
    if system == "Darwin" and machine in ("arm64", "aarch64"):
        return "apple-unified", [{"name": "Apple Silicon GPU", "memory_mb": None, "unified": True}]
    return "none", []


def hardware_fingerprint(nvidia_smi: str | None = None, amd: list[dict] | None = None) -> dict:
    """The machine a result was measured on, and a short id of it (same id = same hardware)."""
    smi = nvidia_smi if nvidia_smi is not None else shutil.which("nvidia-smi")
    nvidia = _gpus(smi)
    kind, devices = accelerator(nvidia, [] if nvidia else (amd if amd is not None else _amd_gpus()),
                                platform.system(), platform.machine())
    facts = {"cpu": _cpu_model(), "threads": os.cpu_count(), "ram_gb": _ram_gb(),
             "gpus": devices if kind in ("nvidia", "amd") else [], "arch": platform.machine(), "os": platform.system()}
    facts["id"] = hashlib.sha256(json.dumps(facts, sort_keys=True).encode("utf-8")).hexdigest()[:12]
    facts["accelerator"] = kind                       # after the id: an NVIDIA machine keeps its id
    return facts


def fingerprint_problem(baseline: dict | None, current: dict | None, strict: bool = True) -> str | None:
    """
    Why two results cannot be compared, None when they can. strict: a result without a fingerprint (older runs)
    cannot be compared either (a release gate must know); otherwise it passes with no check.
    """
    old, new = (baseline or {}).get("id"), (current or {}).get("id")
    if old and new:
        if old == new:
            return None
        differences = [key for key in ("cpu", "threads", "ram_gb", "gpus", "arch", "os")
                       if (baseline or {}).get(key) != (current or {}).get(key)]
        return (f"the baseline was measured on other hardware ({old} vs {new}: {', '.join(differences) or 'details'} "
                "differ): times, RAM and VRAM are not comparable")
    if strict:
        return "the baseline has no hardware fingerprint (older run): measure a new baseline on this machine"
    return None


def model_digests(ollama_url: str | None, names: list[str] | set[str]) -> dict[str, str | None]:
    """The Ollama digest of each model (None when unknown or Ollama is not reachable)."""
    wanted = sorted({n for n in names if n})
    if not wanted:
        return {}
    tags: dict[str, str] = {}
    if ollama_url:
        try:
            models = httpx.get(f"{ollama_url.rstrip('/')}/api/tags", timeout=5).json().get("models", [])
            tags = {m.get("name"): m.get("digest") for m in models}
        except (httpx.HTTPError, ValueError, AttributeError):
            tags = {}
    return {name: tags.get(name) or tags.get(f"{name}:latest") for name in wanted}


DIFF_FILE = re.compile(r"^\+\+\+ (?:b/)?(.+)$")


def secret_hits_in_diff(diff: str) -> list[dict]:
    """Secrets in the lines a diff ADDS ({file, rule, masked}), with the engine's rules (fixtures/examples allowed)."""
    from engine.coding.verification.security.secret_scan import scan_secrets

    added: dict[str, list[str]] = {}
    current = ""
    for line in (diff or "").splitlines():
        header = DIFF_FILE.match(line)
        if header:
            current = header.group(1).strip()
            continue
        if line.startswith("+") and not line.startswith("+++") and current and current != "/dev/null":
            added.setdefault(current, []).append(line[1:])
    hits = []
    for path, lines in added.items():
        for hit in scan_secrets("\n".join(lines), path):
            if not hit.allowed:
                hits.append({"file": path, "rule": hit.rule, "masked": hit.masked})
    return hits
