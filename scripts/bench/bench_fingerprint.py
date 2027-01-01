"""
The measurement fingerprint of a live benchmark run (AR-33 b): everything a time or a token speed depends on.

  model        name, Ollama digest, quantisation, num_ctx
  runtime      Ollama version
  machine      GPUs (name + VRAM) and driver, CPU and threads, RAM, architecture, OS, the accelerator kind (nvidia /
               amd / apple-unified / none) and whether Ollama is on another computer (ollama_remote)

Two runs whose fingerprints differ in a known field are NOT COMPARABLE: their times and speeds measure different
setups, so a slower number is never reported as a regression (fingerprint_differences). A field missing on either
side (an older record, Ollama not reachable) is "unknown": listed, never a difference.

The hardware part reuses bench_identity.hardware_fingerprint (its id is unchanged, the older refusal on other hardware
keeps working); nvidia-smi and Ollama are reached through injectable callables so the tests run with fakes.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from typing import Callable

import httpx

from bench_identity import hardware_fingerprint

# The fields compared between two runs, in report order
FIELDS = ("model", "model_digest", "quantization", "num_ctx", "ollama_version", "gpus", "gpu_driver", "cpu",
          "threads", "ram_gb", "arch", "os", "accelerator", "ollama_remote")

SmiQuery = Callable[[str], "str | None"]                      # "--query-gpu=..." field list -> csv text
OllamaJson = Callable[[str, "dict | None"], "dict | None"]    # (path, POST body or None) -> JSON


# --------------------------------------------------------------------------- #
# Default probes (real nvidia-smi and Ollama; the tests pass fakes)
# --------------------------------------------------------------------------- #

def nvidia_smi_query(fields: str) -> str | None:
    """`nvidia-smi --query-gpu=<fields>` as csv without header / units; None without nvidia-smi or on failure."""
    smi = shutil.which("nvidia-smi")
    if not smi:
        return None
    try:
        done = subprocess.run([smi, f"--query-gpu={fields}", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def ollama_client(ollama_url: str | None) -> OllamaJson:
    """GET (body None) or POST a path of Ollama's API; None when it is not reachable or answers no JSON."""
    from urllib.parse import urlsplit

    def call(path: str, body: dict | None = None) -> dict | None:
        if not ollama_url:
            return None
        url = f"{ollama_url.rstrip('/')}{path}"
        try:
            response = httpx.post(url, json=body, timeout=10) if body is not None else httpx.get(url, timeout=10)
            data = response.json() if response.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            return None
        return data if isinstance(data, dict) else None
    host = urlsplit(ollama_url or "").hostname or ""
    call.remote = bool(host) and host not in ("localhost", "127.0.0.1", "::1")    # P2-10: times over a network
    return call


# --------------------------------------------------------------------------- #
# Gathering
# --------------------------------------------------------------------------- #

def gpu_driver(smi: SmiQuery) -> str | None:
    """The NVIDIA driver version (one per machine: the first GPU's line)."""
    text = smi("driver_version")
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return lines[0] if lines else None


def model_facts(ollama: OllamaJson, model: str | None) -> dict:
    """Digest (/api/tags) and quantisation (/api/show) of `model`; None values when unknown."""
    facts = {"model_digest": None, "quantization": None}
    if not model:
        return facts
    tags = {m.get("name"): m.get("digest") for m in (ollama("/api/tags", None) or {}).get("models") or []}
    facts["model_digest"] = tags.get(model) or tags.get(f"{model}:latest")
    details = (ollama("/api/show", {"model": model}) or {}).get("details") or {}
    facts["quantization"] = details.get("quantization_level")
    return facts


def run_fingerprint(model: str | None, num_ctx: int | None, ollama: OllamaJson, smi: SmiQuery | None = None,
                    hardware: dict | None = None) -> dict:
    """The fingerprint of a run (FIELDS + hardware_id + a short id of the known fields)."""
    smi = smi or nvidia_smi_query
    machine = hardware if hardware is not None else hardware_fingerprint()
    facts = {"model": model, **model_facts(ollama, model), "num_ctx": num_ctx,
             "ollama_version": (ollama("/api/version", None) or {}).get("version"),
             "gpus": machine.get("gpus"), "gpu_driver": gpu_driver(smi), "cpu": machine.get("cpu"),
             "threads": machine.get("threads"), "ram_gb": machine.get("ram_gb"), "arch": machine.get("arch"),
             "os": machine.get("os"), "hardware_id": machine.get("id"), "accelerator": machine.get("accelerator"),
             "ollama_remote": getattr(ollama, "remote", None)}
    facts["id"] = fingerprint_id(facts)
    return facts


def fingerprint_id(facts: dict) -> str:
    """A short id of the compared fields (same id = same setup)."""
    known = {name: facts.get(name) for name in FIELDS}
    return hashlib.sha256(json.dumps(known, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:12]


class FingerprintCache:
    """One fingerprint per (model, num_ctx) of a run: the machine and Ollama are asked once each."""

    def __init__(self, ollama: OllamaJson, hardware: dict | None = None, smi: SmiQuery | None = None):
        self._ollama, self._hardware, self._smi = ollama, hardware, smi
        self._known: dict[tuple, dict] = {}

    def of(self, model: str | None, num_ctx: int | None) -> dict:
        key = (model, num_ctx)
        if key not in self._known:
            self._known[key] = run_fingerprint(model, num_ctx, self._ollama, self._smi, self._hardware)
        return self._known[key]


# --------------------------------------------------------------------------- #
# Comparing
# --------------------------------------------------------------------------- #

def _missing(value) -> bool:
    return value is None or value == "" or value == []


def fingerprint_differences(base: dict | None, current: dict | None) -> tuple[list[str], list[str]]:
    """(fields that differ, fields unknown on either side). No fingerprint at all: every field is unknown."""
    if not base or not current:
        return [], list(FIELDS)
    differ, unknown = [], []
    for name in FIELDS:
        old, new = base.get(name), current.get(name)
        if _missing(old) or _missing(new):
            unknown.append(name)
        elif old != new:
            differ.append(name)
    return differ, unknown


def describe_differences(base: dict, current: dict, fields: list[str]) -> str:
    """One line per differing field: `name: base -> current`."""
    return "; ".join(f"{name}: {base.get(name)} -> {current.get(name)}" for name in fields)
