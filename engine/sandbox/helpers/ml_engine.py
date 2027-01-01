"""
Helper of the AI / ML Research agent run in the TRAINING Python (the environment with PyTorch / pyarrow), inside the
task sandbox: python -I ml_engine.py '<json request>'. Network off unless the tool opened it for a declared download.

Request: {"operation", "args", "outputs"}. Answer: one line "CARLEGID_ML_RESULT {json}" with
{"ok", "result", "files", "error", "missing"} ("missing" = the module that is not installed).

Operations:
  profile     runs a script (runpy, in its folder, with its argv) under torch.profiler (CPU + CUDA, memory) for its
              whole run, or for `steps` profiler steps when the script calls tracker / prof.step(); returns the top
              operators by self CUDA and self CPU time, the peak CUDA memory, the time shares of data loading, host
              <-> device copies, optimizer steps and GPU idling, and NAMES the bottleneck; writes the Chrome trace
              (.json) and, with memory_snapshot, a CUDA memory snapshot (.pickle, readable at pytorch.org/memory_viz)
              as NEW files in the outputs folder
  to_jsonl    .parquet / .arrow / .feather (one file or a Hugging Face folder) -> NEW JSONL files in the outputs
              folder (at most max_rows rows each), so the engine's leakage check reads them
  measure     a toy model built from layer sizes trained for a few steps on the GPU: the measured peak memory (used to
              check the budget formulas on this machine)
Nothing is written outside the outputs folder; nothing replaces an existing file.
"""

from __future__ import annotations

import json
import os
import re
import runpy
import sys
import time
from pathlib import Path

MARKER = "CARLEGID_ML_RESULT "


def _answer(**data) -> None:
    print(MARKER + json.dumps(data, default=str), flush=True)


def _free(folder: Path, stem: str, suffix: str) -> Path:
    stem = re.sub(r"[^\w.-]+", "_", stem)[:80] or "out"
    candidate = folder / f"{stem}{suffix}"
    index = 2
    while candidate.exists():
        candidate = folder / f"{stem}_{index}{suffix}"
        index += 1
    return candidate


def profile(args: dict, outputs: Path) -> dict:
    import torch
    from torch.profiler import ProfilerActivity, profile as torch_profile

    script = Path(args["script"]).resolve()
    argv = [str(a) for a in args.get("argv") or []]
    cuda = torch.cuda.is_available()
    activities = [ProfilerActivity.CPU] + ([ProfilerActivity.CUDA] if cuda else [])
    files = []
    if cuda and args.get("memory_snapshot"):
        torch.cuda.memory._record_memory_history(max_entries=100_000)
    if cuda:
        torch.cuda.reset_peak_memory_stats()
    sys.argv = [str(script), *argv]
    sys.path.insert(0, str(script.parent))
    os.chdir(script.parent)
    started = time.perf_counter()
    error = None
    with torch_profile(activities=activities, profile_memory=True, record_shapes=False) as prof:
        try:
            runpy.run_path(str(script), run_name="__main__")
        except SystemExit as exc:
            if exc.code not in (None, 0):
                error = f"the script exited with code {exc.code}"
        except Exception as exc:                                   # the user's code failed: report it, keep the data
            error = f"{type(exc).__name__}: {exc}"
    wall = time.perf_counter() - started
    events = prof.key_averages()

    def cuda_time(e) -> float:
        return float(getattr(e, "self_device_time_total", None) or getattr(e, "self_cuda_time_total", 0) or 0)

    rows = []
    for e in events:
        rows.append({"name": e.key, "calls": e.count, "self_cpu_ms": e.self_cpu_time_total / 1000,
                     "self_cuda_ms": cuda_time(e) / 1000,
                     "cuda_memory_mb": float(getattr(e, "self_device_memory_usage", 0)
                                             or getattr(e, "self_cuda_memory_usage", 0) or 0) / 2**20})
    total_cpu = sum(r["self_cpu_ms"] for r in rows) or 1e-9
    total_cuda = sum(r["self_cuda_ms"] for r in rows)

    def share(pattern: str, key: str, total: float) -> float:
        return 100 * sum(r[key] for r in rows if re.search(pattern, r["name"], re.I)) / (total or 1e-9)

    shares = {
        "data_loading_cpu_percent": share(r"DataLoader|__next__|collate", "self_cpu_ms", total_cpu),
        "host_device_copies_percent": share(r"Memcpy|aten::copy_|aten::to\b|_to_copy", "self_cuda_ms" if total_cuda
                                            else "self_cpu_ms", total_cuda or total_cpu),
        "optimizer_cpu_percent": share(r"Optimizer\.step|optimizer", "self_cpu_ms", total_cpu),
        "gpu_busy_percent_of_wall": (100 * total_cuda / 1000 / wall) if cuda and wall else None,
    }
    if shares["data_loading_cpu_percent"] > 30:
        bottleneck = "data loading (the GPU waits for batches: more DataLoader workers, pin_memory, faster decoding)"
    elif shares["host_device_copies_percent"] > 25:
        bottleneck = "host <-> device copies (keep tensors on the GPU, pin_memory + non_blocking, fewer .item() calls)"
    elif cuda and shares["gpu_busy_percent_of_wall"] is not None and shares["gpu_busy_percent_of_wall"] < 40:
        bottleneck = ("CPU-bound / GPU idle (Python overhead, small kernels: larger batches, torch.compile, fewer "
                      "synchronisations)")
    elif cuda:
        top = max(rows, key=lambda r: r["self_cuda_ms"]) if rows else None
        bottleneck = f"GPU compute, dominated by {top['name']}" if top else "GPU compute"
    else:
        top = max(rows, key=lambda r: r["self_cpu_ms"]) if rows else None
        bottleneck = f"CPU compute (no CUDA GPU), dominated by {top['name']}" if top else "CPU compute"
    trace = _free(outputs, f"{script.stem}_trace", ".json")
    prof.export_chrome_trace(str(trace))
    files.append(str(trace))
    if cuda and args.get("memory_snapshot"):
        snapshot = _free(outputs, f"{script.stem}_memory_snapshot", ".pickle")
        torch.cuda.memory._dump_snapshot(str(snapshot))
        torch.cuda.memory._record_memory_history(enabled=None)
        files.append(str(snapshot))
    result = {"wall_s": wall, "cuda": cuda, "device": torch.cuda.get_device_name(0) if cuda else "cpu",
              "torch": torch.__version__, "peak_cuda_memory_mb": torch.cuda.max_memory_allocated() / 2**20 if cuda
              else None, "shares": shares, "bottleneck": bottleneck,
              "top_cuda": sorted(rows, key=lambda r: -r["self_cuda_ms"])[:15] if cuda else [],
              "top_cpu": sorted(rows, key=lambda r: -r["self_cpu_ms"])[:15], "script_error": error}
    return {"result": result, "files": files}


def to_jsonl(args: dict, outputs: Path) -> dict:
    import pyarrow as pa
    import pyarrow.feather as feather
    import pyarrow.parquet as pq

    limit = int(args.get("max_rows") or 2_000_000)
    files, converted = [], []
    for raw in args["paths"]:
        source = Path(raw)
        suffix = source.suffix.lower()
        if suffix == ".parquet":                                 # streamed: one batch in memory at a time
            parquet = pq.ParquetFile(source)
            total, columns = parquet.metadata.num_rows, parquet.schema_arrow.names
            batches = parquet.iter_batches(batch_size=4096)
        else:
            if suffix == ".feather":
                table = feather.read_table(source)
            else:                                                # .arrow: IPC stream (datasets) or file
                with pa.memory_map(str(source)) as handle:
                    try:
                        table = pa.ipc.open_stream(handle).read_all()
                    except pa.ArrowInvalid:
                        handle.seek(0)
                        table = pa.ipc.open_file(handle).read_all()
            total, columns = table.num_rows, table.column_names
            batches = table.slice(0, limit).to_batches()
        target = _free(outputs, f"{source.parent.name}_{source.stem}", ".jsonl")
        written = 0
        with target.open("x", encoding="utf-8") as out:
            for batch in batches:
                for row in batch.slice(0, limit - written).to_pylist():
                    out.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
                written = min(limit, written + batch.num_rows)
                if written >= limit:
                    break
        files.append(str(target))
        converted.append({"source": str(source), "jsonl": str(target), "rows": total,
                          "written": written, "columns": columns})
    return {"result": converted, "files": files}


def measure(args: dict, outputs: Path) -> dict:
    import torch

    if not torch.cuda.is_available():
        return {"result": {"cuda": False, "note": "no CUDA GPU: nothing to measure"}}
    sizes = [int(v) for v in args.get("sizes") or [1024, 4096, 4096, 1024]]
    batch = int(args.get("batch") or 64)
    device = "cuda"
    torch.cuda.reset_peak_memory_stats()
    base = torch.cuda.memory_allocated()
    layers = []
    for a, b in zip(sizes, sizes[1:]):
        layers += [torch.nn.Linear(a, b), torch.nn.ReLU()]
    model = torch.nn.Sequential(*layers[:-1]).to(device)
    optimizer = torch.optim.AdamW(model.parameters())
    x = torch.randn(batch, sizes[0], device=device)
    for _ in range(int(args.get("steps") or 2)):
        optimizer.zero_grad(set_to_none=True)
        model(x).pow(2).mean().backward()
        optimizer.step()
    torch.cuda.synchronize()
    return {"result": {"cuda": True, "device": torch.cuda.get_device_name(0), "torch": torch.__version__,
                       "params": sum(p.numel() for p in model.parameters()), "batch": batch, "sizes": sizes,
                       "peak_mb": (torch.cuda.max_memory_allocated() - base) / 2**20,
                       "steady_mb": (torch.cuda.memory_allocated() - base) / 2**20}}


OPERATIONS = {"profile": profile, "to_jsonl": to_jsonl, "measure": measure}


def main() -> None:
    try:
        request = json.loads(sys.argv[1])
        outputs = Path(request["outputs"])
        outputs.mkdir(parents=True, exist_ok=True)
        done = OPERATIONS[request["operation"]](request.get("args") or {}, outputs)
        _answer(ok=True, result=done.get("result"), files=done.get("files", []))
    except ModuleNotFoundError as exc:
        _answer(ok=False, missing=exc.name, error=f"{exc.name} is not installed in this Python")
    except Exception as exc:                                     # reported to the tool, never a traceback dump
        _answer(ok=False, error=f"{type(exc).__name__}: {exc}")


if __name__ == "__main__":
    main()
