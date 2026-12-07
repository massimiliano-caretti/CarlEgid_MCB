"""
FEAT-16: the compute precision and the adapter initialisations from the base weights of a LoRA / QLoRA run (hyper
"compute_dtype" and "lora_init", engine/domains/science/mlresearch/training/hyperparams.py, which also checks what the
backend, the method and the installed peft allow). Without them nothing here runs and every plan is the one of before.

  adjust(plan, hyper, model)            plan side: the compute dtype asked for (refused where the GPU has no bf16) and
                                        the peak of the initialisation (fp32 factors of the widest adapted weight),
                                        refused when it does not fit; the reason, "" when the run can go
  keep_initial(model, run_dir, hyper)   worker: the adapter as initialised, saved once in <run>/adapter_init (a resume
                                        initialises again the same way, the checkpoint's weights then load over it)
  save(model, adapter_dir, run_dir, hyper)   worker: the trained adapter, converted for the ORIGINAL base weights
  convert(trained, initial, out)        the conversion, on the safetensors bytes (numpy only: no torch, no peft)
  export_source(path, run_dir, folder)  a checkpoint of such a run, converted into its export folder first

PiSSA (16-bit base) puts the top singular vectors of each adapted weight W into the adapter and trains on the residual
W - s B0 A0; OLoRA does the same with the QR factors, and works on a quantised base too (peft dequantises, factors and
quantises the residual again). The trained adapter therefore belongs to the residual base. Converted, it belongs to the
original one: W + s (B A - B0 A0) = W + s [B | -B0] [A ; A0], a plain LoRA of rank 2r whose alpha keeps the scaling
(2 alpha; alpha x sqrt 2 with rank-stabilised LoRA). The export, the merge and the bf16 evaluation then read an
ordinary adapter. On a quantised base the residual was trained quantised: the converted adapter on the original
weights carries that small quantisation gap, as any QLoRA adapter does.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any

INITIAL = "adapter_init"                  # <run>/adapter_init: the adapter before the first step
WEIGHTS, CONFIG = "adapter_model.safetensors", "adapter_config.json"
MARKER = "carlegid_init.json"             # beside a converted adapter: what it was converted from
# Peak of the initialisation: the widest adapted matrix (hidden x WIDEST x hidden, as lora_memory.DORA_WIDTH) held in
# fp32 about four times (the weight, its two factors, the product taken away from it)
WIDEST, INIT_COPIES = 5.5, 4
DTYPES = {"F64": "<u8", "F32": "<u4", "F16": "<u2", "BF16": "<u2"}   # floats, read as their bits
SIGN = {"<u8": 1 << 63, "<u4": 1 << 31, "<u2": 1 << 15}             # the sign bit flips the value's sign


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #

def init_peak_mb(model: Any, plan: Any, hyper: dict) -> int:
    """VRAM while peft initialises the adapter (before any activation): the base, the adapter and the fp32 work."""
    from lora_memory import BASE_BYTES, CUDA_OVERHEAD_MB, MB, lora_params

    quant = hyper.get("quantization") or ("4bit" if plan.method == "qlora" else "none")
    weights = model.params_b * 1e9 * BASE_BYTES.get(quant, 2.0)
    adapter = lora_params(model, plan.lora_rank, hyper.get("target_modules")) * 4
    work = model.hidden * model.hidden * WIDEST * 4 * INIT_COPIES
    return int((weights + adapter + work) / MB) + CUDA_OVERHEAD_MB


def adjust(plan: Any, hyper: dict, model: Any) -> str:
    """The asked compute dtype and initialisation into a usable plan; the refusal ("" = it can run)."""
    asked = hyper.get("compute_dtype")
    if asked and plan.device != "cpu":                   # a CPU run was refused by hyperparams.compatibility
        if asked == "bf16" and plan.dtype != "bf16":
            return f"compute_dtype bf16: this GPU has no bf16 (the plan computes in {plan.dtype}); choose fp16"
        if asked != plan.dtype:
            plan.notes.append(f"Compute precision asked for: {asked} (the plan's own is {plan.dtype}); fp16 trains "
                              "with a loss scaler, which skips the steps whose gradients overflow")
            plan.dtype = asked
    init = hyper.get("lora_init")
    if not init:
        return ""
    if plan.device == "mps":
        return f"lora_init {init}: the SVD / QR of the base weights is not available on Apple MPS here"
    peak = init_peak_mb(model, plan, hyper)
    if plan.budget_mb and peak > plan.budget_mb:
        return (f"lora_init {init}: initialising the adapter needs about {peak} MB, {plan.budget_mb} MB usable; "
                "leave it to peft's own initialisation")
    plan.estimated_mb = max(int(plan.estimated_mb or 0), peak)
    how = "the top singular vectors (an SVD)" if init == "pissa" else "the QR factors"
    plan.notes.append(f"Adapter initialisation {init}: {how} of every adapted weight once before the first step; the "
                      f"saved adapter is converted for the original base (rank {2 * plan.lora_rank})")
    return ""


# --------------------------------------------------------------------------- #
# The worker
# --------------------------------------------------------------------------- #

def keep_initial(model: Any, run_dir: Path, hyper: dict, main: bool = True) -> Path | None:
    """The adapter as peft initialised it, saved once (rank 0 under DDP); None without PiSSA / OLoRA."""
    if not hyper.get("lora_init"):
        return None
    folder = Path(run_dir) / INITIAL
    if main and not (folder / WEIGHTS).is_file():
        model.save_pretrained(str(folder))
    return folder


def save(model: Any, adapter_dir: Path, run_dir: Path, hyper: dict) -> None:
    """The trained adapter; with PiSSA / OLoRA converted for the original base (rank 2r)."""
    model.save_pretrained(str(adapter_dir))
    if hyper.get("lora_init"):
        convert(Path(adapter_dir), Path(run_dir) / INITIAL, Path(adapter_dir))
        print(f"Adapter converted for the original base weights ({hyper['lora_init']}: rank x 2)", flush=True)


# --------------------------------------------------------------------------- #
# The conversion
# --------------------------------------------------------------------------- #

def read_safetensors(path: Path) -> tuple[dict | None, dict[str, tuple[str, Any]]]:
    """(the metadata, name -> (dtype, array of the value's bits)); ValueError for a non-float tensor."""
    import numpy as np

    raw = Path(path).read_bytes()
    size = int.from_bytes(raw[:8], "little")
    header = json.loads(raw[8:8 + size])
    meta = header.pop("__metadata__", None)
    tensors = {}
    for name, info in header.items():
        kind = DTYPES.get(info["dtype"])
        if kind is None:
            raise ValueError(f"{path}: {name} is {info['dtype']}, not a floating-point tensor")
        start, end = info["data_offsets"]
        width = np.dtype(kind).itemsize
        array = np.frombuffer(raw, dtype=kind, count=(end - start) // width, offset=8 + size + start)
        tensors[name] = (info["dtype"], array.reshape(info["shape"]))
    return meta, tensors


def write_safetensors(path: Path, tensors: dict[str, tuple[str, Any]], meta: dict | None) -> None:
    """The safetensors file (header padded to 8 bytes), written to a temporary name first, then renamed."""
    import numpy as np

    header: dict[str, Any] = {}
    chunks, offset = [], 0
    for name in sorted(tensors):
        dtype, array = tensors[name]
        data = np.ascontiguousarray(array).tobytes()
        header[name] = {"dtype": dtype, "shape": list(array.shape), "data_offsets": [offset, offset + len(data)]}
        chunks.append(data)
        offset += len(data)
    if meta:
        header["__metadata__"] = meta
    text = json.dumps(header, separators=(",", ":")).encode("utf-8")
    text += b" " * (-len(text) % 8)
    temporary = Path(path).with_name(Path(path).name + ".part")
    with open(temporary, "wb") as handle:
        handle.write(len(text).to_bytes(8, "little"))
        handle.write(text)
        for data in chunks:
            handle.write(data)
    os.replace(temporary, path)


def converted_config(config: dict) -> dict:
    """The adapter_config.json of the converted adapter: twice the rank, the same scaling, a plain initialisation."""
    out = dict(config)
    out["r"] = int(config["r"]) * 2
    out["lora_alpha"] = config["lora_alpha"] * (math.sqrt(2) if config.get("use_rslora") else 2)
    out["init_lora_weights"] = True
    for key in ("rank_pattern", "alpha_pattern"):
        if config.get(key):
            out[key] = {name: value * 2 for name, value in config[key].items()}
    return out


def convert(trained: Path, initial: Path, out: Path) -> dict:
    """
    out = the trained adapter (folder) minus the initial one, as a plain LoRA of twice the rank for the original base;
    the record written beside it (MARKER). A folder already converted is left as it is. ValueError when the two
    adapters do not match.
    """
    trained, initial, out = Path(trained), Path(initial), Path(out)
    if (trained / MARKER).is_file():
        record = json.loads((trained / MARKER).read_text(encoding="utf-8"))
        if trained == out:
            return record
        raise ValueError(f"{trained}: already converted")
    for folder in (trained, initial):
        if not (folder / WEIGHTS).is_file():
            raise ValueError(f"{folder}: no {WEIGHTS} (the adapter before training is needed to convert it)")
    import numpy as np

    meta, now = read_safetensors(trained / WEIGHTS)
    _, start = read_safetensors(initial / WEIGHTS)
    if set(now) != set(start):
        raise ValueError(f"{trained} and {initial}: not the same adapter (different tensors)")
    tensors = {}
    for name, (dtype, value) in now.items():
        first_dtype, first = start[name]
        if first_dtype != dtype or first.shape != value.shape:
            raise ValueError(f"{name}: {dtype} {value.shape} after training, {first_dtype} {first.shape} before")
        if ".lora_A." in name:
            tensors[name] = (dtype, np.concatenate([value, first], axis=0))
        elif ".lora_B." in name:
            tensors[name] = (dtype, np.concatenate([value, first ^ value.dtype.type(SIGN[DTYPES[dtype]])], axis=1))
        else:
            raise ValueError(f"{name}: only lora_A / lora_B weights can be converted")
    config = json.loads((trained / CONFIG).read_text(encoding="utf-8"))
    start_config = json.loads((initial / CONFIG).read_text(encoding="utf-8")) if (initial / CONFIG).is_file() else {}
    out.mkdir(parents=True, exist_ok=True)
    write_safetensors(out / WEIGHTS, tensors, meta)
    (out / CONFIG).write_text(json.dumps(converted_config(config), indent=2), encoding="utf-8")
    record = {"lora_init": str(start_config.get("init_lora_weights") or config.get("init_lora_weights")),
              "rank": int(config["r"]), "converted_rank": int(config["r"]) * 2, "from": str(trained),
              "initial": str(initial)}
    (out / MARKER).write_text(json.dumps(record, indent=1), encoding="utf-8")
    return record


def export_source(path: Path, run_dir: Path, folder: Path) -> Path:
    """The folder a checkpoint exports from: itself, or (PiSSA / OLoRA run) its conversion in <folder>/adapter."""
    path, initial = Path(path), Path(run_dir) / INITIAL
    if not (initial / WEIGHTS).is_file() or not (path / WEIGHTS).is_file() or (path / MARKER).is_file():
        return path
    out = Path(folder) / "adapter"                       # converted again at every export: never a stale copy
    convert(path, initial, out)
    return out
