"""
finetune_run export (I213 E2): a finished run's adapter into Ollama, through scripts/training/lora_export.py.

Without `run` it only plans: the Modelfile and <run>/export/export.json are written (additive, in the run folder),
the commands come back to be read; nothing converts, nothing reaches Ollama. With `run: true` (asked through the
permission dialog, the owner only, one fine-tuning job at a time, ollama on the PATH, the disk holding the estimate +
the D114 margin) the same plan runs as a background job of the chat: `train_lora.py --export-ollama ... --run`, on
the host (approved: `ollama create` talks to the local Ollama server and a snap Ollama reads the files itself). Its
progress is export.json's status (finetune_read status shows it; ml_train status <job> its log).

UNS-7: `checkpoint` (final by default, latest, best, a name: finetune_read checkpoints) exports a saved checkpoint
into <run>/export/<checkpoint>/; `imatrix` (merged route) adds llama-imatrix over `calibration` (a local text file,
else the run's train.jsonl) before llama-quantize --imatrix, -ngl / threads from the VRAM planner
(tools/export_sources.py offload). That pass is a GPU job of the one-at-a-time rule (training/run_record.py
active_gpu_export): it waits for the fine-tuning's preemptible lease (owner away, a chat turn takes the VRAM back:
training/lease_keeper.py on the export folder's gpu.json / lease.json). Without these arguments the plan, the command
and the answer are the ones of before.

FEAT-16: route `nvfp4` reaches no Ollama: the adapter merged in 16 bit, then <run>/export/nvfp4/, a compressed-tensors
NVFP4 (weight-only) folder for vLLM (scripts/training/nvfp4_export.py, CPU); ollama is not needed on the PATH.
"""

from __future__ import annotations

import asyncio
import re
import shlex
import shutil
import sys
import time
from pathlib import Path

from engine.core.service_views import PermissionsSandbox
from engine.domains.science.mlresearch.tools.common import _settings
from engine.domains.science.mlresearch.training import run_files as files
from engine.domains.science.mlresearch.training import run_record
from engine.tools.framework.base import ToolContext, ToolResult

EXPORT_TIMEOUT_S = 6 * 3600
GPU_EXPORT_TIMEOUT_S = 7 * 24 * 3600          # an imatrix pass may wait days for the owner to be away, like a run


def _sandbox(context: ToolContext) -> PermissionsSandbox:
    """The services the export uses: the settings and the chat's shells (AR-11)."""
    return context.services


def _python(run_dir: Path, settings) -> str:
    """The run's training Python (the merge and the converters need its torch)."""
    from engine.domains.science.mlresearch import training_python

    return str(files.read_json(run_dir / files.PLAN).get("python") or training_python(settings))


def _base(args: dict, run_dir: Path) -> str | None:
    return str(args.get("base_model") or files.read_json(run_dir / files.PLAN).get("base_model") or "") or None


def _plan(args: dict, run_dir: Path, settings, offload: dict | None = None) -> object:
    from engine.domains.science.mlresearch import load_train_lora

    llamacpp = getattr(getattr(settings, "llamacpp", None), "binary", "") or ""
    train = load_train_lora()
    return train.plan_export(
        run_dir / files.ADAPTER, str(args.get("route") or "adapter"), str(args.get("ollama_base") or ""),
        str(args.get("name") or ""), str(args.get("quantize") or ""), _python(run_dir, settings), _base(args, run_dir),
        llamacpp_binary=llamacpp, checkpoint=str(args.get("checkpoint") or ""), imatrix=bool(args.get("imatrix")),
        calibration=str(args.get("calibration") or ""), offload=offload,
        rounding=train.options_of(settings).merge_rounding)           # PC-5.1: mlresearch.training_merge_rounding


def _command(plan, run_dir: Path, args: dict, settings) -> list[str]:
    """train_lora.py --export-ollama with the same choices: it re-plans in the job and runs the commands."""
    from engine.domains.science.mlresearch import TRAIN_LORA

    command = [sys.executable, str(TRAIN_LORA), "--export-ollama", str(run_dir / files.ADAPTER), "--route", plan.route,
               "--name", plan.name, "--python", _python(run_dir, settings)]
    if args.get("ollama_base"):
        command += ["--ollama-base", str(args["ollama_base"])]
    if args.get("quantize") and plan.route == "merged":
        command += ["--quantize", str(args["quantize"]).upper()]
    base = _base(args, run_dir)
    command += ["--base-model", base] if base else []
    if plan.checkpoint:
        command += ["--checkpoint", plan.checkpoint["name"]]
    if plan.imatrix:
        command += ["--imatrix", "--imatrix-ngl", str(plan.imatrix["ngl"]), "--threads", str(plan.imatrix["threads"]),
                    "--gpu-lease"]
        command += ["--calibration", str(args["calibration"])] if args.get("calibration") else []
    return command + ["--run"]


def _structured(plan, ran: bool, **extra) -> dict:
    return {"operation": "export", "route": plan.route, "name": plan.name, "folder": plan.folder,
            "modelfile": plan.modelfile, "commands": plan.command_lines(), "steps": plan.steps, "notes": plan.notes,
            "disk_mb": plan.disk_mb, "ram_mb": plan.ram_mb, "outputs": plan.outputs, "llama_cpp": plan.llama_cpp,
            "ran": ran, **{key: getattr(plan, key) for key in ("checkpoint", "imatrix") if getattr(plan, key)}, **extra}


def _gpu_pass(plan) -> bool:
    """True when the export runs an importance-matrix pass (not when its cached matrix is reused)."""
    return bool(plan.imatrix) and not plan.imatrix.get("reused")


async def kind_export(kind: str, run_dir: Path, args: dict, context: ToolContext) -> ToolResult:
    """UNS-28: the export of an embedding / voice run (training/kinds/adoption.py: never put to use by itself)."""
    from engine.domains.science.mlresearch.tools import lora
    from engine.domains.science.mlresearch.training.kinds import adoption

    try:
        data = await asyncio.to_thread(adoption.export, kind, run_dir, args, lora._sandbox(context).settings,
                                       context.user_id)
    except ValueError as exc:
        return ToolResult.failure(f"not exported: {exc}")
    return ToolResult(adoption.describe(data), structured=data)


async def export(args: dict, context: ToolContext) -> ToolResult:
    from engine.domains.science.mlresearch.tools import lora

    refusal = lora._owner_refusal(context)
    if refusal:
        return ToolResult.failure(f"not exported: {refusal}")
    run_dir, refusal = lora.run_dir_of(str(args.get("handle") or ""), context)
    if run_dir is None:
        return ToolResult.failure(refusal)
    from engine.domains.science.mlresearch.training import kinds

    kind = kinds.of_job(files.read_json(run_dir / files.PLAN))
    if kind != kinds.LORA:                                          # UNS-28: an embedding model / a voice
        return await kind_export(kind, run_dir, args, context)
    from_checkpoint = str(args.get("checkpoint") or "final").strip().lower() != "final"
    if not from_checkpoint and files.final_weights(run_dir) is None:     # an adapter, or a full model (FEAT-14)
        status = files.read_json(run_dir / files.RUN).get("status") or files.WAITING
        return ToolResult.failure(f"{run_dir.name} has no adapter yet (it is {status}): export a finished run, or "
                                  "one of its checkpoints (finetune_read checkpoints)")
    settings = lora._sandbox(context).settings
    args = await _resolved(args, run_dir, context)
    offload = await _offload(args, run_dir, context)
    plan = await asyncio.to_thread(_plan, args, run_dir, settings, offload)
    if plan.refusal:
        return ToolResult.failure(f"not exported: {plan.refusal}")
    run = bool(args.get("run"))
    if run:
        refusal = await _run_refusal(plan, context)
        if refusal:
            return ToolResult.failure(f"not exported: {refusal}")
    from engine.domains.science.mlresearch import load_train_lora

    await asyncio.to_thread(load_train_lora().write_plan, plan)
    estimate = (f"about {plan.disk_mb / 1024:.1f} GB of disk" + (f" and {plan.ram_mb / 1024:.1f} GB of RAM for the "
                                                                   "merge" if plan.ram_mb else "") + " (estimates)")
    if plan.imatrix:
        estimate += (f"; importance matrix {'reused' if plan.imatrix['reused'] else 'computed first'}, "
                     f"-ngl {plan.imatrix['ngl']}, about {plan.imatrix['seconds_estimate'] / 60:.0f} min")
    if plan.checkpoint:
        estimate += f"; from {plan.checkpoint['name']} (step {plan.checkpoint['step']})"
    if not run and plan.imatrix:
        short = await asyncio.to_thread(_disk_refusal, plan, context)          # the run would be refused: say it now
        plan.notes += [f"a run would be refused now: {short}"] if short else []
    target = f"NVFP4 folder {plan.outputs.get('nvfp4')}" if plan.route == "nvfp4" else f"Ollama model {plan.name}"
    if not run:
        where = "" if plan.route == "nvfp4" else f" Modelfile: {plan.outputs['modelfile']}."
        return ToolResult(f"Export of {run_dir.name} planned ({plan.route} route, {target}, {estimate}).{where} "
                          "Commands:\n" + "\n".join(plan.command_lines())
                          + "".join(f"\nNote: {note}" for note in plan.notes)
                          + "\nNothing ran: finetune_run export with run: true runs them (asks).",
                          structured=_structured(plan, False))
    name = await _launch(context, run_dir, _command(plan, run_dir, args, settings), plan)
    return ToolResult(f"Export of {run_dir.name} started as job {name} ({plan.route} route, {len(plan.commands)} steps, "
                      f"{estimate}); it ends with "
                      + (f"the {target}" if plan.route == "nvfp4" else f"`ollama create {plan.name}`")
                      + f". Progress: finetune_read status handle={run_dir.name} (export), log: ml_train status name={name}.",
                      structured=_structured(plan, True, job=name))


async def _resolved(args: dict, run_dir: Path, context: ToolContext) -> dict:
    """The call's arguments with a calibration file resolved like any path of the call (it must exist)."""
    from engine.domains.science.mlresearch.tools.common import _existing

    if not args.get("calibration"):
        return args
    path = _existing(args["calibration"], context, "calibration text file")
    return {**args, "calibration": str(path)}


async def _offload(args: dict, run_dir: Path, context: ToolContext) -> dict | None:
    """The VRAM planner's -ngl / threads, measured only for an importance matrix of the merged route."""
    from engine.domains.science.mlresearch.tools.export_sources import offload

    base = _base(args, run_dir)
    if not args.get("imatrix") or str(args.get("route") or "") != "merged" or not base or not Path(base).is_dir():
        return None
    return {**await offload(context, Path(base)), "lease": True}       # the engine keeps the pass's GPU lease


async def _run_refusal(plan, context: ToolContext) -> str:
    root = run_record.runs_root(_sandbox(context).settings)
    active = await asyncio.to_thread(run_record.active_run, root)
    if active:
        return f"{active['handle']} is {active['status']} (one fine-tuning job at a time)"
    exporting = await asyncio.to_thread(run_record.active_gpu_export, root)
    if exporting:
        return f"{exporting['handle']} is {exporting['status']} (one GPU job at a time)"
    if shutil.which("ollama") is None and plan.route != "nvfp4":
        return "ollama is not on the PATH"
    return _disk_refusal(plan, context)


def _disk_refusal(plan, context: ToolContext) -> str:
    """'' when the disk holds the export's estimate + the D114 margin."""
    margin = float(_settings(context).training_disk_margin_gb) * 1024
    disk = run_record.disk_refusal(Path(plan.folder).parent, plan.disk_mb, margin)
    return disk.replace("the run needs", "the export needs") if disk else ""


async def _launch(context: ToolContext, run_dir: Path, command: list[str], plan=None) -> str:
    """The export as a background shell of the chat on the host (the owner approved it), registered in ml_jobs;
    with an importance-matrix pass, the GPU on, its gpu.json at once (the one-GPU-job rule) and its lease kept."""
    from engine.domains.science.mlresearch.tools.train import _jobs, _save_jobs
    from engine.sandbox.core import PURPOSE_SESSION, plan_for

    name = "ml_export_" + re.sub(r"[^\w-]+", "_", run_dir.name)[:24]
    export_dir = run_dir / "export"
    gpu = plan is not None and _gpu_pass(plan)
    sandbox = plan_for(context, purpose=PURPOSE_SESSION, writable=[run_dir], cwd=export_dir, network=True,
                       network_reason="ollama create talks to the local Ollama server", gpu=gpu,
                       timeout_s=GPU_EXPORT_TIMEOUT_S if gpu else EXPORT_TIMEOUT_S, isolate=False)
    text = " ".join(shlex.quote(part) for part in command)
    process = await _sandbox(context).shells.start_background(context.conversation_id, name, text, export_dir,
                                                             context.workspace / "logs", plan=sandbox)
    if gpu:
        _keep_gpu_lease(context, Path(plan.folder), process, run_dir.name)
    jobs = _jobs(context)
    kind = "NVFP4" if plan is not None and plan.route == "nvfp4" else "Ollama"      # FEAT-16
    jobs[name] = {"run_dir": str(export_dir), "what": f"{kind} export of {run_dir.name}", "started": time.time(),
                  "kind": "lora_export"}
    _save_jobs(context, jobs)
    return name


def _keep_gpu_lease(context: ToolContext, folder: Path, process, handle: str) -> None:
    """gpu.json says running (the job's pid) from the start; the lease keeper writes lease.json beside it."""
    from engine.domains.science.mlresearch.training.lease_keeper import keep_lease

    files.write_json(folder / "gpu.json", {"status": files.RUNNING, "holds_gpu": False, "pid": process.process.pid,
                                           "reason": "the export's first steps (merge, convert) run on the CPU"})
    files.write_json(folder / "lease.json", {"state": files.PAUSE, "reason": "the lease keeper starts"})
    keep_lease(context.services, folder, lambda: process.process.returncode is None, record="gpu.json",
               lease="lease.json", holder=f"importance matrix {handle}")
