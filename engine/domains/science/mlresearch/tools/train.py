"""The MlTrainTool tool."""

from __future__ import annotations

import asyncio
import json
import math
import shlex
import shutil
import time
from pathlib import Path
from typing import Any

import yaml

from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import operations_input_schema

from engine.domains.science.mlresearch.tools import specs
from engine.domains.science.mlresearch.tools.common import (
    ERRORS,
    HF_DOWNLOAD,
    _args,
    _chart,
    _existing,
    _nested,
    _outputs,
    _path,
    _result,
    _settings,
    measured_vram,
)
from engine.core.service_views import PermissionsSandbox, SettingsView


JOB_PREFIX = "ml_"


# --------------------------------------------------------------------------- #
# ml_train
# --------------------------------------------------------------------------- #

def _job(name: str) -> str:
    import re

    cleaned = re.sub(r"[^\w-]+", "_", str(name or "")).strip("_")[:32]
    if not cleaned:
        raise ValueError("give the job a name")
    return JOB_PREFIX + cleaned


def _jobs_file(context: ToolContext) -> Path:
    return context.workspace / "ml_jobs.json"


def _jobs(context: ToolContext) -> dict:
    try:
        return json.loads(_jobs_file(context).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_jobs(context: ToolContext, jobs: dict) -> None:
    _jobs_file(context).parent.mkdir(parents=True, exist_ok=True)
    _jobs_file(context).write_text(json.dumps(jobs, indent=2), encoding="utf-8")


def job_status(run_dir: Path) -> dict:
    """Metrics of a running / finished job read from its run folder: last values, NaN, the early-stop reason."""
    from engine.domains.science.mlresearch import registry

    metrics = {}
    for file in sorted(p for p in (run_dir / "metrics").rglob("*") if p.is_file()):
        points = registry.read_metric(file)
        if points:
            values = [v for _, v in points]
            finite = [v for v in values if math.isfinite(v)]
            metrics[file.relative_to(run_dir / "metrics").as_posix()] = {
                "points": len(points), "last_step": points[-1][0], "last": values[-1],
                "best": min(finite) if finite else None, "non_finite": len(values) - len(finite)}
    stopped = (run_dir / "STOPPED").read_text(encoding="utf-8").strip() if (run_dir / "STOPPED").is_file() else ""
    checkpoints = sorted(p.name for p in (run_dir / "checkpoints").glob("step_*")) if (run_dir / "checkpoints").is_dir() \
        else []
    return {"metrics": metrics, "early_stop": stopped or None, "checkpoints": len(checkpoints),
            "latest_checkpoint": checkpoints[-1] if checkpoints else None}


def _set_status(run_dir: Path, status: str) -> None:
    meta = run_dir / "meta.yaml"
    try:
        data = yaml.safe_load(meta.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return
    code = {"RUNNING": 1, "FINISHED": 3, "FAILED": 4, "KILLED": 5}[status]
    if data.get("status") == code:
        return
    data["status"] = code
    data["end_time"] = int(time.time() * 1000)
    meta.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")       # CarlEgid's own run metadata


# The parts of the description that name the fine-tuning tools (engine/core/features.py "finetuning"): with the
# feature off they are left out (set_finetuning, tool_variants.py), on = the description as before, byte-identical
RESUMABLE_TEXT = " and the resumable fine-tuning runs"
# ml_train stop on a LoRA run asks its supervisor to checkpoint and stop; a stop asked this long ago and not yet
# honoured (a hung worker) is a kill at the next stop (I213 F3)
LORA_KILL_AFTER_S = 600
FINETUNE_TEXT = " LoRA / QLoRA fine-tuning: finetune_read / finetune_run."


class MlTrainTool(DomainTool):
    name = "ml_train"
    group = "science"
    read_only = False
    path_scope = "shell"
    path_arguments = ("script", "project")
    description = (
        "Runs training as a BACKGROUND job of the chat in the training Python (sandboxed, GPU allowed, network off "
        "unless network_reason declares a download, which asks the Hugging Face download consent): start (a "
        "script; the run is recorded in the registry with git commit, seed, config; refused when needed_mb exceeds "
        "the usable free VRAM), status (process state, metrics, early-stop reason, checkpoints, log tail, a NEW "
        "loss-chart PNG), stop (kill, or graceful through the tracker), list (this chat's jobs" + RESUMABLE_TEXT
        + ")." + FINETUNE_TEXT + " Scripts log with `from carlegid_ml import Tracker` (tracker.log(step, "
        "loss=...) stops on NaN / divergence; tracker.checkpoint_path(step); tracker.resume_step()). Starting asks "
        "the user. Estimate memory first: ml_budget. Each action's arguments: find_tools 'ml_train <action>'.")
    operation_key = "action"
    operations = specs.TRAIN_SPECS
    input_schema = operations_input_schema(operations, key="action", tool_name="ml_train", extra={
        "name": {"type": "string", "description": "Job name (start: absent = the script name; status, stop)"},
        "script": {"type": "string", "description": "Training script (start)"},
        "project": {"type": "string", "description": "Project folder of the registry (start; absent: the script's "
                                                     "folder)"}})
    annotations = ToolAnnotations(idempotent_hint=False, open_world_hint=True)

    def set_finetuning(self, on: bool) -> None:
        """The description variant of the "finetuning" feature (the class's own while it runs)."""
        base = type(self).description
        self.description = base if on else base.replace(RESUMABLE_TEXT, "").replace(FINETUNE_TEXT, "")

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        return _nested(self, arguments, context, ("script", "project"))

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return str(arguments.get("action")) == "start"

    def permission_summary(self, arguments: dict) -> str:
        action = str(arguments.get("action") or "")
        if action == "start":
            return msg("Start a training job in the background: {name}\n{what}", name=str(arguments.get("name") or ""),
                       what=str(arguments.get("script") or _args(arguments).get("script") or ""))
        return msg("Training job: {action} {name}", action=action, name=str(arguments.get("name") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = str(arguments.get("action") or "")
        args = dict(_args(arguments))
        for key in ("script", "project", "name"):
            if arguments.get(key) and not args.get(key):
                args[key] = arguments[key]
        try:
            if action == "list":
                from engine.core.features import active
                from engine.domains.science.mlresearch.tools.lora import resumable_lines

                jobs = _jobs(context)
                lines = [f"- {n}: {j['what']} ({j['run_dir']})" for n, j in jobs.items()]
                if "finetuning" in active(getattr(context.services, "settings", None)):   # their tools are offered
                    lines += await asyncio.to_thread(resumable_lines, context)
                return ToolResult("\n".join(lines) or "No training job in this chat.")
            if action == "start":
                return await self._start(args, context)
            if action == "status":
                return await self._status(args, context)
            if action == "stop":
                return await self._stop(args, context)
        except ERRORS as exc:
            return ToolResult.failure(f"not done: {exc}")
        return ToolResult.failure("action: start, status, stop or list")

    async def _vram_refusal(self, args: dict, context: ToolContext) -> str:
        """'' when the run fits the usable free VRAM now. needed_mb against the free VRAM of every GPU summed; a run
        with `devices` (a plan on a computer with several GPUs, FEAT-17) needs per_gpu_mb on EACH of its GPUs and
        chat_room_mb (the chat model's room when it is not loaded) in what it leaves on all of them."""
        needed = float(args.get("needed_mb") or 0)
        if not needed:
            return ""
        share = float(_settings(context).vram_usable_share)
        per_gpu = await self._devices_refusal(args, share)
        if per_gpu is not None:
            return per_gpu and self._vram_advice(per_gpu, await measured_vram(context))
        vram = await measured_vram(context)
        if not vram["measured"]:
            return ""
        usable = vram["free_mb"] * share
        if needed <= usable:
            return ""
        return self._vram_advice(f"the run needs about {needed:.0f} MB, {usable:.0f} MB of VRAM are usable now "
                                 f"({vram['free_mb']} MB free of {vram['total_mb']} MB)", vram)

    @staticmethod
    async def _devices_refusal(args: dict, share: float) -> str | None:
        """The check on each of the run's GPUs ('' = it fits); None when the run names no GPUs or they cannot be
        read one by one (then the summed check decides, as with one GPU)."""
        from engine.domains.science.mlresearch.training import ddp_launch
        from engine.llm.residency.gpu_memory import devices_shortfall, query_gpu_devices

        run = ddp_launch.physical(list(args.get("devices") or []))
        if not run:
            return None
        found = await query_gpu_devices()
        if not found:
            return None
        per_gpu = float(args.get("per_gpu_mb") or args.get("needed_mb") or 0)
        short = devices_shortfall(found, run, per_gpu, share, float(args.get("chat_room_mb") or 0))
        return (f"the run needs about {per_gpu:.0f} MB on each of GPUs {', '.join(str(index) for index in run)}: "
                + "; ".join(short)) if short else ""

    @staticmethod
    def _vram_advice(shortage: str, vram: dict) -> str:
        held = ", ".join(f"{m['model']} ({m['vram_mb']} MB)" for m in vram["ollama_models"])
        return (f"not started: {shortage}."
                + (f" Ollama holds {held}: ask the user whether to unload them (ml_free_vram asks), never on your own."
                   if held else " Reduce the batch / use checkpointing (ml_budget savings)."))

    async def _launch(self, context: ToolContext, name: str, command: str, cwd: Path, run_dir: Path,
                      network_reason: str) -> Any:
        from engine.domains.framework import online
        from engine.sandbox.core import PURPOSE_SESSION, plan_for

        if network_reason:
            refusal = await online.ensure_online(context, HF_DOWNLOAD, network_reason)
            if refusal:
                raise ValueError(refusal)
        plan = plan_for(context, purpose=PURPOSE_SESSION, writable=[run_dir, cwd], cwd=cwd,
                        network=bool(network_reason), network_reason=network_reason, gpu=True,
                        timeout_s=7 * 24 * 3600)
        services: PermissionsSandbox = context.services
        return await services.shells.start_background(context.conversation_id, name, command, cwd,
                                                               context.workspace / "logs", plan=plan)

    async def _start(self, args: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.mlresearch import TRACKER, registry, repro, training_python
        from engine.security.guards.destructive_guard import guard_tool_call

        script = _existing(args.get("script"), context, "training script")
        project = _path(args.get("project"), context) or script.parent
        name = _job(args.get("name") or script.stem)
        refusal = await self._vram_refusal(args, context)
        if refusal:
            return ToolResult.failure(refusal)
        seed = args.get("seed")
        services: SettingsView = context.services
        python = training_python(services.settings)
        git = await asyncio.to_thread(repro.git_state, project)
        tags = {"carlegid.job": name, "carlegid.script": str(script)}
        if "commit" in git:
            tags.update({"mlflow.source.git.commit": git["commit"], "carlegid.git.dirty": str(git["dirty"]).lower()})
        report = await asyncio.to_thread(repro.report, python, project, script, [int(seed)] if seed is not None
                                         else None)
        store = registry.store_of(project, str(_settings(context).registry_dir or registry.STORE))
        logged = await asyncio.to_thread(registry.log_run, store, str(args.get("experiment") or project.name),
                                         name[len(JOB_PREFIX):], args.get("config") or {}, {},
                                         int(seed) if seed is not None else None, tags, (), report, "RUNNING")
        run_dir = Path(logged["folder"])
        shutil.copy2(TRACKER, run_dir / "carlegid_ml.py")
        settings = _settings(context)
        env = {"CARLEGID_ML_RUN_DIR": str(run_dir), "PYTHONPATH": str(run_dir),
               "CARLEGID_ML_DIVERGENCE_FACTOR": str(settings.divergence_factor),
               "CARLEGID_ML_WARMUP": str(settings.warmup_steps), "CUBLAS_WORKSPACE_CONFIG": ":4096:8",
               "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_DATASETS_OFFLINE": "1"}
        if seed is not None:
            env["PYTHONHASHSEED"] = str(int(seed))
        if args.get("network_reason"):
            for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE"):
                env.pop(key)
        argv = [str(a) for a in args.get("argv") or []]
        command = " ".join([*(f"{k}={shlex.quote(v)}" for k, v in env.items()), shlex.quote(python), "-u",
                            shlex.quote(str(script)), *map(shlex.quote, argv)])
        guard = await guard_tool_call(self, {"command": command}, context, command=command, cwd=project)
        if guard:
            return guard
        try:
            process = await self._launch(context, name, command, project, run_dir, str(args.get("network_reason") or ""))
        except ValueError as exc:
            await asyncio.to_thread(_set_status, run_dir, "FAILED")
            return ToolResult.failure(str(exc))
        jobs = _jobs(context)
        jobs[name] = {"run_dir": str(run_dir), "what": str(script), "started": time.time(), "kind": "script"}
        _save_jobs(context, jobs)
        missing = report.get("determinism", {}).get("missing") or []
        text = (f"Started in the background: job '{name}' (PID {process.process.pid}), run {logged['run_id']} in "
                f"{run_dir}. Python: {python}. Log: {process.log_path}. Network: "
                f"{'on (' + str(args.get('network_reason')) + ')' if args.get('network_reason') else 'off'}.\n"
                "The script must log with carlegid_ml.Tracker (it is on its PYTHONPATH) for live metrics and early "
                "stop. Check it with ml_train status.")
        if missing:
            text += f"\nDeterminism not set in the script: {', '.join(missing)}."
        if seed is not None:
            text += (f"\nA result is never one run: run {_settings(context).default_seeds} seeds of this configuration "
                     "(mlresearch.default_seeds), then ml_stats seeds.")
        return ToolResult(text)

    async def _status(self, args: dict, context: ToolContext) -> ToolResult:
        name = _job(args.get("name"))
        job = _jobs(context).get(name)
        if not job:
            return ToolResult.failure(f"no training job named {name} in this chat")
        run_dir = Path(job["run_dir"])
        services: PermissionsSandbox = context.services
        process = services.shells.background(context.conversation_id).get(name)
        code = process.process.returncode if process else None
        state = "running" if process and code is None else (f"ended (exit code {code})" if process else
                                                              "not running (CarlEgid restarted or the job was cleared)")
        if job.get("kind") == "lora":
            from engine.domains.science.mlresearch.tools.lora import run_status

            data = await asyncio.to_thread(run_status, run_dir)
        elif job.get("kind") == "lora_export":                 # finetune_run export run: true (I213 E2)
            from engine.domains.science.mlresearch.training.run_files import read_json

            state = await asyncio.to_thread(read_json, run_dir / "export.json")
            data = {key: state.get(key) for key in ("route", "name", "status", "step", "step_label", "command_lines")}
        else:
            data = await asyncio.to_thread(job_status, run_dir) if job.get("kind") == "script" else {}
        data["state"] = state
        if process:
            data["log_tail"] = "\n".join(process.log_path.read_text(encoding="utf-8", errors="replace")
                                         .splitlines()[-15:]) if process.log_path.is_file() else ""
        if process and code is not None and job.get("kind") == "script":
            await asyncio.to_thread(_set_status, run_dir, "FAILED" if code or data.get("early_stop") else "FINISHED")
        files = []
        watched = next((m for m in ("loss", "train_loss", "train/loss", "val_loss", "eval_loss")
                        if m in data.get("metrics", {})), None)
        if watched and data["metrics"][watched]["points"] >= 2:
            from engine.domains.science.mlresearch import registry

            points = registry.read_metric(run_dir / "metrics" / watched)
            series = [{"label": watched, "x": [p[0] for p in points], "y": [p[1] for p in points]}]
            files.append(await asyncio.to_thread(_chart, series, f"{name}_{watched}", _outputs(context)))
        return _result(f"ml_train status {name}", data, files)

    async def _stop(self, args: dict, context: ToolContext) -> ToolResult:
        name = _job(args.get("name"))
        job = _jobs(context).get(name)
        if not job:
            return ToolResult.failure(f"no training job named {name} in this chat")
        run_dir = Path(job["run_dir"])
        if args.get("graceful") and job.get("kind") == "script":
            (run_dir / "STOP_REQUESTED").write_text("requested by the user\n", encoding="utf-8")
            return ToolResult(f"Graceful stop requested: {name} ends at its next tracker.should_stop() check (it can "
                              "save a checkpoint first). ml_train stop without graceful kills it.")
        if job.get("kind") == "lora" and not args.get("force"):
            asked = await self._stop_lora(run_dir, context)
            if asked is not None:
                return asked
        services: PermissionsSandbox = context.services
        stopped = await services.shells.stop_background(context.conversation_id, name)
        if job.get("kind") == "script":
            await asyncio.to_thread(_set_status, run_dir, "KILLED")
        return ToolResult(f"Job {name} stopped." if stopped else f"Job {name} was not running.", ok=True)

    @staticmethod
    async def _stop_lora(run_dir: Path, context: ToolContext) -> ToolResult | None:
        """
        A LoRA run stops through its supervisor (I213 F3): stop_request.json, the worker saves a checkpoint, the
        supervisor stops and frees the GPU, the run stays resumable. Killing the shell would lose the steps since the
        last checkpoint and leave the run "running" in run.json. None = kill the shell instead: the run is no longer
        active (nothing to save), or a stop asked LORA_KILL_AFTER_S ago was not honoured (a hung worker).
        """
        from engine.domains.science.mlresearch.tools.lora import stop as lora_stop
        from engine.domains.science.mlresearch.training import run_files as files

        status = files.read_json(run_dir / files.RUN).get("status") or files.WAITING
        if status not in files.ACTIVE:
            return None
        asked_at = float(files.read_json(run_dir / files.STOP_REQUEST).get("at") or 0)
        if asked_at and time.time() - asked_at > LORA_KILL_AFTER_S:
            return None
        if asked_at:
            return ToolResult(f"Stop already asked for {run_dir.name} {time.time() - asked_at:.0f} s ago: it stops at "
                              "its next step after saving a checkpoint. ml_train stop force: true kills it now (the "
                              f"steps since its last checkpoint are lost); after {LORA_KILL_AFTER_S // 60} min a "
                              "second stop kills it too.")
        return await lora_stop(run_dir.name, context)
