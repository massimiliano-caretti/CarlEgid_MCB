"""
UNS-7 / I213 E1: importance-matrix GGUF on the merged route of lora_export.py. llama.cpp's llama-imatrix runs the
f16 GGUF over a calibration text (lora_calibration.py, offline) and llama-quantize --imatrix uses the result, which
keeps more of the model at 3-5 bits than a plain quantisation. Standard library only; nothing runs here.

  binaries   llama-imatrix beside the llama-quantize lora_ollama.find_llamacpp found (b12359 ships both beside
             llama-server), else on the PATH; never installed
  types      the quantisation types the installed llama-quantize lists (`llama-quantize --help`, read once per
             binary), within OFFERED; a type it does not list is refused
  cache      <export>/imatrix/imatrix-<key>.gguf, key = the model (base weights, adapter weights: names, sizes,
             times) + the calibration's sha256 + the context: a second export of the same source reuses it
  offload    -ngl from the VRAM the engine's planner leaves after the chat model's room (offload_layers), threads
             from the CPU count; the engine passes both and "lease" (it keeps the GPU lease: the pass waits for it);
             the command line measures nothing (CPU unless --imatrix-ngl) and has no lease to wait for
  run        lora_imatrix_run.py wraps the binary: it waits for the engine's GPU lease, gives way to the chat (stop,
             wait, start again), writes <output>.partial.gguf and renames it only when the run succeeded
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

IMATRIX_BINARY = "llama-imatrix.exe" if sys.platform == "win32" else "llama-imatrix"
RUNNER = Path(__file__).resolve().with_name("lora_imatrix_run.py")
CONTEXT = 512                          # llama-imatrix's own default chunk length
MAX_CHUNKS = 400
# Offered types (rough GGUF size as a share of the f16 file); the imatrix ones are those it improves (not Q8_0)
OFFERED = {"Q4_K_M": 0.30, "Q5_K_M": 0.36, "Q6_K": 0.41, "Q8_0": 0.53, "Q3_K_M": 0.24, "Q4_K_S": 0.28,
           "Q5_K_S": 0.34, "IQ3_XXS": 0.19, "IQ3_M": 0.23, "IQ4_XS": 0.27, "IQ4_NL": 0.28}
IMATRIX_TYPES = tuple(name for name in OFFERED if name != "Q8_0")
GPU_FLOPS, CPU_FLOPS = 2.0e13, 3.0e11  # labelled guesses of an imatrix pass's effective speed (estimate only)
_types_cache: dict[tuple[str, int], tuple[str, ...]] = {}


# --------------------------------------------------------------------------- #
# The binaries and the types they offer
# --------------------------------------------------------------------------- #

def find_imatrix(quantize: Path | None) -> Path | None:
    if quantize is not None and (Path(quantize).parent / IMATRIX_BINARY).is_file():
        return Path(quantize).parent / IMATRIX_BINARY
    found = shutil.which(IMATRIX_BINARY)
    return Path(found) if found else None


def parse_types(help_text: str) -> tuple[str, ...]:
    """The type names a `llama-quantize --help` lists (aliases left out)."""
    return tuple(match.group(1) for match in re.finditer(r"^\s*\d+\s+or\s+([A-Z0-9_]+)\s*:(.*)$", help_text, re.M)
                 if "alias for" not in match.group(2))


def installed_types(quantize: Path | None, run=subprocess.run) -> tuple[str, ...]:
    """The OFFERED types the installed llama-quantize knows (its --help, read once per binary and version)."""
    if quantize is None or not Path(quantize).is_file():
        return ()
    key = (str(quantize), Path(quantize).stat().st_mtime_ns)
    if key not in _types_cache:
        try:
            done = run([str(quantize), "--help"], capture_output=True, text=True, timeout=20)
            listed = set(parse_types((done.stdout or "") + (done.stderr or "")))
        except (OSError, subprocess.SubprocessError):
            listed = set()
        _types_cache[key] = tuple(name for name in OFFERED if name in listed)
    return _types_cache[key]


# --------------------------------------------------------------------------- #
# Cache key, offload, estimates
# --------------------------------------------------------------------------- #

def _identity(folder: Path, patterns: tuple[str, ...]) -> list:
    found = []
    for pattern in patterns:
        for path in sorted(Path(folder).glob(pattern)):
            if path.is_file():
                stat = path.stat()
                found.append([path.name, stat.st_size, stat.st_mtime_ns])
    return found


def cache_key(base_model: Path, adapter: Path, calibration_sha: str, context: int = CONTEXT) -> str:
    """16 hex digits naming the imatrix of this merged model over this calibration text (no weight is hashed)."""
    identity = {"base": _identity(base_model, ("config.json", "*.safetensors", "*.bin")),
                "adapter": _identity(adapter, ("adapter_config.json", "adapter_model.*")),
                "calibration": calibration_sha, "context": int(context)}
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:16]


def model_layers(base_model: Path) -> int:
    try:
        config = json.loads((Path(base_model) / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    text = config.get("text_config") if isinstance(config.get("text_config"), dict) else {}
    return int(config.get("num_hidden_layers") or text.get("num_hidden_layers") or 0)


def offload_layers(usable_mb: float, model_mb: float, layers: int) -> int:
    """-ngl for a model of model_mb in `layers` layers when usable_mb of VRAM is free for it (999 = all of it)."""
    if usable_mb <= 0 or model_mb <= 0 or layers <= 0:
        return 0
    if usable_mb >= model_mb:
        return 999
    return max(0, min(layers, int(usable_mb / (model_mb / (layers + 1)))))      # +1: embeddings and output


def default_threads() -> int:
    """Half the logical CPUs (about the physical cores), so the chat and the desktop keep the rest."""
    return max(1, (os.cpu_count() or 2) // 2)


def estimate_seconds(f16_mb: float, tokens: int, ngl: int, layers: int) -> int:
    """A labelled guess: 2 FLOP per parameter per token at a GPU / CPU speed, by the share of layers offloaded."""
    parameters = f16_mb * 1024 * 1024 / 2
    share = 1.0 if ngl >= 999 or (layers and ngl > layers) else (ngl / layers if layers else 0.0)
    flops = 2 * parameters * max(tokens, 1)
    return int(flops * share / GPU_FLOPS + flops * (1 - share) / CPU_FLOPS) + 30


# --------------------------------------------------------------------------- #
# The step
# --------------------------------------------------------------------------- #

def command(imatrix: Path, f16: Path, calibration: str, output: Path, state: Path, lease: Path | None, chunks: int,
            ngl: int, threads: int, context: int = CONTEXT) -> list[str]:
    """The supervised llama-imatrix command (lora_imatrix_run.py around the binary); lease None: no engine to wait for."""
    partial = output.with_name(output.stem + ".partial.gguf")
    return [sys.executable, str(RUNNER), "--state", str(state), *(["--lease", str(lease)] if lease else []),
            "--partial", str(partial), "--output", str(output), "--", str(imatrix), "-m", str(f16), "-f", str(calibration), "-o", str(partial),
            "-c", str(context), "--chunks", str(chunks), "-ngl", str(ngl), "-t", str(threads), "--no-ppl"]


def chunks_of(tokens: int, context: int = CONTEXT) -> int:
    return max(1, min(MAX_CHUNKS, tokens // context))


def plan_step(run_dir: Path, folder: Path, adapter: Path, base_model: str, quantize: str, calibration: str,
              offload: dict | None, quantize_binary: Path | None, base_mb: float) -> dict:
    """
    The imatrix part of a merged export: {"refusal"} or {"command" (None when the cached matrix is reused), "file",
    "reused", "calibration" (lora_calibration.Calibration), "disk_mb", "seconds", "public" (what the plan shows)}.
    """
    from lora_calibration import from_file, from_training

    imatrix = find_imatrix(quantize_binary)
    if imatrix is None:
        return {"refusal": f"imatrix: {IMATRIX_BINARY} was not found beside llama-quantize nor on the PATH "
                           "(llama.cpp's build ships it; set llamacpp.binary or LLAMA_CPP_DIR): nothing is installed"}
    if quantize not in IMATRIX_TYPES:
        return {"refusal": f"imatrix: choose a quantisation it improves ({', '.join(IMATRIX_TYPES)})"
                           + (f"; {quantize} does not use an importance matrix" if quantize else "")}
    cache_dir = Path(run_dir) / "export" / "imatrix"
    if calibration:
        text = from_file(Path(calibration))
    else:
        plan_json = Path(run_dir) / "plan.json"
        try:
            data_dir = json.loads(plan_json.read_text(encoding="utf-8")).get("data_dir") or ""
        except (OSError, ValueError):
            data_dir = ""
        if not data_dir:
            return {"refusal": f"imatrix: {plan_json} names no training data folder: give a local calibration text "
                               "file"}
        text = from_training(Path(data_dir) / "train.jsonl", cache_dir)
    if text.refusal:
        return {"refusal": f"imatrix: {text.refusal}"}
    key = cache_key(Path(base_model), adapter, text.sha256)
    output = cache_dir / f"imatrix-{key}.gguf"
    reused = output.is_file()
    layers = model_layers(Path(base_model))
    ngl = int((offload or {}).get("ngl") or 0)
    threads = int((offload or {}).get("threads") or default_threads())
    chunks = chunks_of(text.tokens())
    seconds = 0 if reused else estimate_seconds(base_mb, chunks * CONTEXT, ngl, layers)
    lease = Path(folder) / "lease.json" if (offload or {}).get("lease") else None      # the engine keeps one
    step = command(imatrix, Path(folder) / "model-f16.gguf", text.path, output, Path(folder) / "gpu.json", lease,
                   chunks, ngl, threads)
    public = {"type": quantize, "file": str(output), "key": key, "reused": reused, "calibration": text.public(),
              "chunks": chunks, "context": CONTEXT, "ngl": ngl, "threads": threads, "layers": layers,
              "seconds_estimate": seconds, "binary": str(imatrix), "gpu_lease": bool(lease)}
    disk = 0 if reused else max(16.0, base_mb * 0.002) + (text.bytes / (1024 * 1024) if text.text else 0)
    return {"command": None if reused else step, "file": output, "reused": reused, "calibration": text,
            "disk_mb": disk, "seconds": seconds, "public": public}
