"""
I213 E2: what a LoRA plan will cost, for finetune_read plan and train_lora.py's plan: backend, memory, speed, disk,
energy. Standard library only. Every number says where it comes from ("basis"):

  measured     a finished run on THIS machine (same reproducibility hardware_fingerprint) with the same base model,
               method, backend and step shape: its seconds per step, peak VRAM and average power
  scaled       a run on this machine with another shape: its seconds per step scaled by parameters x tokens per step
  estimate     no run measured here: memory and disk from lora_memory.py; speed from 6 x parameters FLOPs per trained
               token (forward, recomputed forward, backward to the inputs; the frozen base has no weight gradients)
               at an ASSUMED effective throughput per accelerator; energy not estimated (no power reading to start
               from): the supervisor measures it during the run
The caps (mlresearch.training_max_hours / _max_energy_wh) are compared with the estimate: a run over them stops at
the cap with a resumable checkpoint. I213 E4: keep_gate_lines prints a finished run's keep gate (keep_gate.py).
"""

from __future__ import annotations

import json
import math
from pathlib import Path

ASSUMED_TFLOPS = {"cuda": 25.0, "hip": 20.0, "xpu": 10.0, "mps": 5.0, "cpu": 0.3}   # effective, NOT measured
FLOPS_PER_PARAM_TOKEN = 6
QLORA_SLOWDOWN = 1.3                           # 4-bit weights dequantized at every matmul (rough)
SHAPE = ("method", "backend", "seq_len", "batch_size", "grad_accum", "device")


def _read(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _number(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _params_b(job: dict) -> float | None:
    """The run's base size: plan.json "model" (since E2), else its base folder's weights (16-bit) when it exists."""
    known = _number((job.get("model") or {}).get("params_b"))
    if known:
        return known
    folder = Path(str(job.get("base_model") or ""))
    size = sum(p.stat().st_size for p in folder.glob("*.safetensors")) if folder.is_dir() else 0
    return size / 2 / 1e9 if size else None


def measured_runs(root: Path, fingerprint: str) -> list[dict]:
    """Finished or stopped runs of this machine with measured steps, newest first."""
    rows = []
    folders = [path for path in Path(root).iterdir() if path.is_dir()] if Path(root).is_dir() else []
    for run_dir in sorted(folders, key=lambda path: path.stat().st_mtime, reverse=True):
        metrics = _read(run_dir / "metrics" / "run_metrics.json")
        wall, steps = _number(metrics.get("train_wall_s")), _number(metrics.get("steps"))
        if not wall or not steps or _read(run_dir / "reproducibility.json").get("hardware_fingerprint") != fingerprint:
            continue
        job = _read(run_dir / "plan.json")
        rows.append({"handle": run_dir.name, "base_model": job.get("base_model"), "params_b": _params_b(job),
                     "plan": job.get("plan") or {}, "seconds_per_step": wall / steps,
                     "tokens_per_s": _number(metrics.get("tokens_per_s")),
                     "peak_vram_mb": _number(metrics.get("peak_vram_allocated_mb")),
                     "power_w": (_number(metrics.get("energy_wh")) or 0) * 3600 / wall or None})
    return rows


def _tokens_per_step(plan: dict) -> int:
    return int(plan.get("seq_len") or 0) * max(1, int(plan.get("batch_size") or 1)) * max(1, int(plan.get("grad_accum") or 1))


def _same(run: dict, plan: dict, base_model: str) -> bool:
    return run["base_model"] == base_model and all(run["plan"].get(key) == plan.get(key) for key in SHAPE)


def _speed(plan: dict, model: dict, accelerator: str, runs: list[dict], base_model: str) -> tuple[dict, dict | None]:
    """({seconds_per_step, tokens_per_s, basis}, the run it comes from)."""
    exact = next((run for run in runs if _same(run, plan, base_model)), None)
    if exact:
        return {"seconds_per_step": round(exact["seconds_per_step"], 3), "tokens_per_s": exact["tokens_per_s"],
                "basis": f"measured: run {exact['handle']} (same base model and step shape, this machine)"}, exact
    params = _number(model.get("params_b"))
    near = next((run for run in runs if run["params_b"] and _tokens_per_step(run["plan"])
                 and run["plan"].get("method") == plan.get("method")), None)
    if near and params:
        scale = params / near["params_b"] * _tokens_per_step(plan) / _tokens_per_step(near["plan"])
        return {"seconds_per_step": round(near["seconds_per_step"] * scale, 3), "tokens_per_s": None,
                "basis": f"scaled from measured run {near['handle']} on this machine (x{scale:.2f}: parameters and "
                         "tokens per step)"}, near
    tflops = ASSUMED_TFLOPS.get(accelerator or "cpu", ASSUMED_TFLOPS["cpu"])
    if plan.get("dtype") == "fp16" and accelerator in ("cuda", "hip"):
        tflops /= 2                                    # pre-Ampere NVIDIA / older AMD without fast bf16
    flops = FLOPS_PER_PARAM_TOKEN * (params or 0) * 1e9 * (QLORA_SLOWDOWN if plan.get("method") == "qlora" else 1.0)
    per_token = flops / (tflops * 1e12) if flops else 0.0
    return {"seconds_per_step": round(per_token * _tokens_per_step(plan), 3) if per_token else None,
            "tokens_per_s": round(1 / per_token, 1) if per_token else None,
            "basis": f"rough estimate: {FLOPS_PER_PARAM_TOKEN} x parameters FLOPs per token at an ASSUMED "
                     f"{tflops:g} effective TFLOPS ({accelerator or 'cpu'}); no run measured on this machine yet"}, None


def plan_report(plan: dict, model: dict, dataset: dict, accelerator: str, limits: dict, runs: list[dict],
                base_model: str = "", disk_free_mb: float | None = None) -> dict:
    """Backend, memory, speed, disk and energy of the plan, each with its basis (module docstring)."""
    per_step = max(1, int(plan.get("batch_size") or 1)) * max(1, int(plan.get("grad_accum") or 1))
    train = int(dataset.get("train") or 0)
    steps = math.ceil(train / per_step) * max(1, int(plan.get("epochs") or 1)) if plan.get("ok") and train else None
    speed, source = _speed(plan, model, accelerator, runs, base_model) if plan.get("ok") else ({"basis": "no plan"}, None)
    seconds = speed.get("seconds_per_step") * steps if steps and speed.get("seconds_per_step") else None
    speed.update(total_steps=steps, hours=round(seconds / 3600, 2) if seconds else None)
    memory = {"vram_mb": plan.get("estimated_mb"), "budget_mb": plan.get("budget_mb"),
              "basis": "estimate (lora_memory.estimate_mb: weights, adapter state, activations, logits)"}
    if source and source["peak_vram_mb"] and _same(source, plan, base_model):
        memory.update(measured_peak_vram_mb=source["peak_vram_mb"], basis=f"measured: run {source['handle']} "
                      "(peak allocated VRAM); the estimate beside it")
    power = next((run["power_w"] for run in ([source] if source else []) + runs if run["power_w"]), None)
    energy = {"wh": None, "basis": "not estimated: no run with a measured power draw on this machine (the supervisor "
                                   "measures it during the run)"}
    if power and seconds:
        energy = {"wh": round(power * seconds / 3600, 1), "average_w": round(power, 1),
                  "basis": "from the measured average power of a run on this machine x the estimated time"}
    disk = {"run_mb": plan.get("estimated_disk_mb"), "free_mb": round(disk_free_mb) if disk_free_mb is not None else None,
            "margin_mb": limits.get("disk_margin_mb"),
            "basis": "estimate (lora_memory.estimate_disk_mb: kept checkpoints, adapter, merged 16-bit model, GGUF)"}
    warnings = []
    max_h = (_number(limits.get("max_wall_s")) or 0) / 3600
    if speed.get("hours") and max_h and speed["hours"] > max_h:
        warnings.append(f"about {speed['hours']:.1f} h, over the {max_h:.1f} h cap: it stops there with a resumable "
                        "checkpoint")
    if energy["wh"] and limits.get("max_energy_wh") and energy["wh"] > float(limits["max_energy_wh"]):
        warnings.append(f"about {energy['wh']:.0f} Wh, over the {float(limits['max_energy_wh']):.0f} Wh cap: it stops "
                        "there with a resumable checkpoint")
    if disk["free_mb"] is not None and disk["run_mb"] and disk["free_mb"] < disk["run_mb"] + (disk["margin_mb"] or 0):
        warnings.append("not enough free disk for the run + the margin: a start is refused")
    backend = {key: plan.get(key) for key in ("backend", "backend_reason", "chunked_loss", "packing", "recompute",
                                              "full_layers", "offload_layers", "optim", "liger")}
    return {"backend": backend, "memory": memory, "speed": speed, "disk": disk, "energy": energy,
            "caps": {"max_hours": max_h or None, "max_energy_wh": limits.get("max_energy_wh")}, "warnings": warnings}


def format_report(report: dict) -> list[str]:
    speed, energy, disk, memory = report["speed"], report["energy"], report["disk"], report["memory"]
    hours = f"about {speed['hours']} h ({speed['total_steps']} steps)" if speed.get("hours") else "time unknown"
    lines = [f"Memory: {memory.get('vram_mb')} MB [{memory['basis']}]",
             f"Speed: {hours}" + (f", {speed['tokens_per_s']} tok/s" if speed.get("tokens_per_s") else "")
             + f" [{speed['basis']}]",
             f"Disk: {(disk.get('run_mb') or 0) / 1024:.1f} GB [{disk['basis']}]",
             f"Energy: {str(energy['wh']) + ' Wh' if energy.get('wh') else 'unknown'} [{energy['basis']}]"]
    return lines + [f"WARNING: {text}" for text in report["warnings"]]


def keep_gate_lines(run_dir: Path) -> list[str]:
    """I213 E4: a run's advisory keep verdict (<run>/keep_gate.json, keep_gate.py); [] when there is none."""
    gate = _read(Path(run_dir) / "keep_gate.json")
    if not gate.get("verdict"):
        return []
    lines = [f"Keep gate: {gate['verdict'].upper()} - {gate.get('why', '')} (advisory: nothing is deleted)"]
    for name, leg in (gate.get("legs") or {}).items():
        lines.append(f"  {name}: {leg.get('status')}" + (f" - {leg['reason']}" if leg.get("reason") else ""))
    return lines
