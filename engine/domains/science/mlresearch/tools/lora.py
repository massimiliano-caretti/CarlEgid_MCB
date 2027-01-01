"""
finetune_read plan / finetune_run start, resume (tools/finetune.py): the LoRA / QLoRA plan of scripts/training/train_lora.py and its supervised run.
The plan carries a report (scripts/training/lora_report.py, I213 E2): backend, memory, speed, disk and energy, each
number with its basis (measured on this machine, scaled from a measured run, or a labelled estimate).

A start is refused, with the reason, when: the turn is a network user's (owner only); another run holds the GPU (one
GPU job at a time); the plan cannot run; the plan + the chat model's room exceed the usable free VRAM (the chat model
can stay; ml_free_vram frees VRAM with the owner's OK); the disk lacks the run's estimate + the margin (D114). The
run then lives in data/training/lora/<handle>/ under its supervisor (engine/domains/science/mlresearch/training), with
the engine's preemptible GPU lease kept by lease_keeper. `resume: <handle>` continues an interrupted or stopped run
from its last checkpoint: nothing is ever restarted without that call. UNS-4: the optional hyperparameter overrides
(training/hyperparams.py) and a saved YAML configuration (`config`, training/run_config.py) go into the same plan;
without them the plan and the command are exactly the ones of before. UNS-10: `log_to` (training/run_logging.py)
writes TensorBoard / offline W&B logs in the run folder; a start is refused while its library is missing, with the
command to install it (never run). UNS-28: `kind` embedding / voice plans and starts another kind of run under the
same checks and supervisor (training/kinds); absent = lora, the path of before. UNS-23: the base model's file scan
refuses a pickle that would run code, and a base whose own code the owner approved (exact repository + commit) starts
with --trust-remote-code, which train_lora.py checks again and writes into the worker's job; any other never loads it.
"""

from __future__ import annotations

import asyncio
import json
import re
import shlex
import sys
import time
from pathlib import Path
from typing import Any

from engine.core.service_views import PermissionsSandbox
from engine.tools.framework.base import ToolContext, ToolResult

from engine.domains.science.mlresearch.tools.common import _existing, _result, _settings
from engine.domains.science.mlresearch.training import job_handles
from engine.domains.science.mlresearch.training import run_files as files
from engine.domains.science.mlresearch.training import run_record


def _sandbox(context: ToolContext) -> PermissionsSandbox:
    """The services these operations use: the settings and the chat's shells (AR-11)."""
    return context.services


# --------------------------------------------------------------------------- #
# Plan
# --------------------------------------------------------------------------- #

def _configured(args: dict, context: ToolContext) -> dict:
    """The call's arguments over the YAML configuration its `config` names (explicit arguments win)."""
    from engine.domains.science.mlresearch.training import run_config

    if not args.get("config"):
        return args
    return run_config.merged({**args, "config": str(_existing(args["config"], context, "configuration file"))})


async def _facts(args: dict, context: ToolContext) -> dict:
    from engine.domains.science.mlresearch import load_train_lora, training_python
    from engine.domains.science.mlresearch.training import hyperparams, run_logging

    args = await asyncio.to_thread(_configured, args, context)
    hyper = hyperparams.of_arguments(args)                  # ValueError: every value out of bounds, named
    log_to = run_logging.validate(args.get("log_to"))
    base = _existing(args.get("base_model"), context, "base model folder")
    data = _existing(args.get("data"), context, "data folder (train.jsonl / validation.jsonl)")
    objective = hyper.get("objective")
    if objective in ("dpo", "orpo", "simpo", "kto", "cpt", "grpo"):  # FEAT-9 / 13 pairs, marked answers, 12 text, 11 checks
        report = await asyncio.to_thread(_script_check, objective, data)
        if report["problems"]:
            raise ValueError(f"{objective.upper()} data: " + "; ".join(report["problems"]))
    elif await asyncio.to_thread(lambda: _script("vision").is_vision_folder(base)):   # FEAT-10: images in the folder
        report = await asyncio.to_thread(_script_check, "vision", data)
        if report["problems"]:
            raise ValueError("image-text data: " + "; ".join(report["problems"]))
    gate = await asyncio.to_thread(_scanned, base, _sandbox(context).settings)  # UNS-23: before anything loads it
    lora = await asyncio.to_thread(load_train_lora)
    python = training_python(_sandbox(context).settings)
    env = await asyncio.to_thread(lora.detect_env, python)
    hardware = await asyncio.to_thread(lora.detect_hardware, env.python or python)
    try:
        model = await asyncio.to_thread(lora.read_model, base)
    except ValueError as exc:
        raise ValueError(f"base model: {exc}") from exc
    dataset = await asyncio.to_thread(lora.dataset_facts, data)
    if objective == "cpt":                                  # FEAT-12: windows of the sequence length, not lines
        window = int(args.get("max_seq") or CPT_WINDOW)
        windows = max(1, report["characters"] // (lora.CHARS_PER_TOKEN * window))
        dataset = lora.DatasetFacts(train=windows, validation=max(1, windows // 10), p95_tokens=window,
                                    max_tokens=window)
    keep = int(_settings(context).training_keep_checkpoints)
    options = lora.options_of(_sandbox(context).settings)
    options.devices = args.get("devices") or ""                   # PC-5.2: the Devices choice (absent: the settings)
    options.strategy = args.get("strategy") or options.strategy
    plan = lora.plan_training(hardware, env, model, dataset, rank=int(args.get("rank") or 16),
                              epochs=int(args.get("epochs") or 2), max_seq=int(args.get("max_seq") or 0),
                              seed=int(args.get("seed") if args.get("seed") is not None else 42), keep_checkpoints=keep,
                              options=options, hyper=hyper or None)
    limits = run_record.limits_of(_sandbox(context).settings, lora.estimate_disk_mb(model, plan.lora_rank, keep)[1])
    logs = {}
    if log_to != run_logging.NONE:                          # only then is the training Python looked at for them
        names = run_logging.package_names(log_to)
        found = await asyncio.to_thread(lora.package_versions, env.python, names) if env.python else {}
        logs = run_logging.check(log_to, env.python, found)
    return {"lora": lora, "base": base, "data": data, "python": env.python or python, "env": env,
            "hardware": hardware, "model": model, "dataset": dataset, "plan": plan, "limits": limits,
            "hyper": hyper, "args": args, "logs": logs, "trust_remote_code": bool(gate["trust_remote_code"])}


CPT_WINDOW = 2048                                           # FEAT-12: the planned window without max_seq


def _script_check(objective: str, data: Path) -> dict:
    """The data check of scripts/training/lora_dpo.py, lora_prefs.py, lora_cpt.py, lora_grpo.py or lora_vision.py
    (loaded once, standard library only)."""
    script, check = {"dpo": ("dpo", "check_data"), "orpo": ("dpo", "check_data"),
                     "simpo": ("dpo", "check_data"), "kto": ("prefs", "check_kto"),
                     "cpt": ("cpt", "check_data"), "grpo": ("grpo", "check_data"),
                     "vision": ("vision", "check_data")}[objective]
    return getattr(_script(script), check)(data)


def _script(script: str):
    """scripts/training/lora_<script>.py, loaded once by that name (lora_prefs imports lora_dpo by it)."""
    import importlib.util
    import sys

    from engine.domains.science.mlresearch import TRAIN_LORA

    name = f"lora_{script}"
    if str(TRAIN_LORA.parent) not in sys.path:
        sys.path.append(str(TRAIN_LORA.parent))
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, TRAIN_LORA.parent / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def _dpo_data(data: Path) -> dict:
    return _script_check("dpo", data)


def remote_code_approvals(settings) -> Path:
    """Where the owner's trust_remote_code approvals are stored (security/model_scan/remote_code.py)."""
    return Path(settings.paths.data_dir) / "model_hub"


def _scanned(base: Path, settings) -> dict:
    """The model file scan of the base model (security/model_scan): a pickle that would run code is refused; the
    gate says whether the model's own code may run (an active approval of its exact repository + commit)."""
    from engine.security.model_scan import before_load

    gate = before_load(base, remote_code_approvals(settings))
    if gate["refusal"]:
        raise ValueError(f"base model: {gate['refusal']}")
    return gate


async def plan_data(args: dict, context: ToolContext) -> dict:
    """The plan and the facts it was made from (finetune_read plan)."""
    facts = await _facts(args, context)
    root = run_record.runs_root(_sandbox(context).settings)
    unread = getattr(facts["lora"], "sample_unread", None)          # I213 F1: was the export's sample read?
    hardware, free = facts["hardware"].to_dict(), files.free_mb(root)
    runs = await asyncio.to_thread(facts["lora"].measured_runs, root, run_record.hardware_fingerprint(hardware))
    report = facts["lora"].plan_report(facts["plan"].__dict__, facts["model"].__dict__, facts["dataset"].__dict__,
                                       facts["hardware"].accelerator or "cpu", facts["limits"], runs,
                                       str(Path(facts["base"]).resolve()), free)      # I213 E2: each number's basis
    data = {"plan": facts["plan"].__dict__, "model": facts["model"].__dict__, "dataset": facts["dataset"].__dict__,
            "hardware": hardware, "python": facts["python"], "packages": facts["env"].packages, "report": report,
            "limits": facts["limits"], "disk_free_mb": round(free), "runs_folder": str(root),
            "sample_unread": unread(facts["data"]) if callable(unread) else "", "source": "scripts/training/train_lora.py plan_training"}
    if facts["hyper"]:
        data["hyper"] = facts["hyper"]                              # UNS-4: the overrides the plan applied
    if facts["logs"]:
        data["logging"] = facts["logs"]                             # UNS-10: the training logs, what is missing
    if (getattr(facts["plan"], "distributed", None) or {}).get("nodes", 1) > 1:     # PC-5.2: the other computers
        data["join"] = ("python scripts/training/train_lora.py --join <the run folder>/plan.json "
                        "--base-model <the same base model folder there> --data <the same data folder there>")
    return data


async def plan(args: dict, context: ToolContext) -> ToolResult:
    from engine.domains.science.mlresearch.training import kinds

    args = await asyncio.to_thread(_configured, args, context)
    kind = kinds.kind_of(args)                                      # UNS-28 (vision: the LoRA path, FEAT-10)
    if kind != kinds.LORA:
        from engine.domains.science.mlresearch.training.kinds import kind_runs

        return await kind_runs.plan(kind, args, context)
    data = await plan_data(args, context)
    result = _result("finetune_read plan", data)
    result.structured = {"operation": "plan", **data}
    return result


# --------------------------------------------------------------------------- #
# Start / resume
# --------------------------------------------------------------------------- #

def _owner_refusal(context: ToolContext) -> str:
    return "fine-tuning runs only in the owner's own chats" if getattr(context, "restricted", False) else ""


def run_dir_of(handle: str, context: ToolContext) -> tuple[Path | None, str]:
    """The run a job handle (I213 M3) or a run name names: (run_dir, "") or (None, the refusal text)."""
    root = run_record.runs_root(_sandbox(context).settings)
    run_dir, reason = job_handles.resolve(root, handle)
    return (run_dir, "") if run_dir is not None else (None, job_handles.refusal(str(handle or ""), reason))


async def _launch(context: ToolContext, name: str, run_dir: Path, command: list[str], readable: list[Path],
                  python: str, network: bool = False) -> None:
    """The supervisor as a background shell of the chat (sandboxed, GPU on, network off: on only for a run over
    several computers, PC-5.2, whose processes meet at the first computer's address) and its GPU lease."""
    from engine.domains.science.mlresearch import PROJECT_ROOT
    from engine.domains.science.mlresearch.training.lease_keeper import keep_lease
    from engine.sandbox.core import PURPOSE_SESSION, plan_for
    from engine.tools.code.python_session import python_prefix

    sandbox = plan_for(context, purpose=PURPOSE_SESSION, writable=[run_dir],
                       readable=[PROJECT_ROOT, python_prefix(Path(python)), *readable], cwd=run_dir, network=network,
                       gpu=True, timeout_s=7 * 24 * 3600)
    text = " ".join(shlex.quote(part) for part in command)
    process = await _sandbox(context).shells.start_background(context.conversation_id, name, text, run_dir,
                                                             context.workspace / "logs", plan=sandbox)
    files.write_json(run_dir / files.HOST, {"pid": process.process.pid, "user_id": context.user_id,
                                            "conversation_id": context.conversation_id})
    keep_lease(context.services, run_dir, lambda: process.process.returncode is None)
    from engine.domains.science.mlresearch.tools.train import _jobs, _save_jobs

    jobs = _jobs(context)
    jobs[name] = {"run_dir": str(run_dir), "what": f"LoRA run {run_dir.name}", "started": time.time(), "kind": "lora"}
    _save_jobs(context, jobs)


def _when(context: ToolContext) -> str:
    ml = _settings(context)
    if not ml.training_only_when_away:
        return "It starts now"
    return (f"It starts once no chat turn has run for {float(ml.training_away_after_s) / 60:.0f} min "
            "(mlresearch.training_only_when_away)")


async def start(tool: Any, args: dict, context: ToolContext) -> ToolResult:
    from engine.domains.science.mlresearch import TRAIN_LORA
    from engine.domains.science.mlresearch.tools.train import JOB_PREFIX, _job
    from engine.domains.science.mlresearch.training.lease_keeper import chat_room_mb

    refusal = _owner_refusal(context)
    if refusal:
        return ToolResult.failure(f"LoRA not started: {refusal}")
    root = run_record.runs_root(_sandbox(context).settings)
    active = await asyncio.to_thread(run_record.active_run, root) or await asyncio.to_thread(
        run_record.active_gpu_export, root)                         # UNS-7: an export's imatrix pass is a GPU job
    if active:
        return ToolResult.failure(f"LoRA not started: {active['handle']} is {active['status']} (one GPU job at a time)")
    if args.get("resume"):
        return await resume(str(args["resume"]), context)
    from engine.domains.science.mlresearch.training import kinds

    args = await asyncio.to_thread(_configured, args, context)
    kind = kinds.kind_of(args)                                      # UNS-28: embedding / voice / image runs
    if kind != kinds.LORA:
        from engine.domains.science.mlresearch.training.kinds import kind_runs

        return await kind_runs.start(tool, kind, args, context)
    facts = await _facts(args, context)
    plan_, args = facts["plan"], facts["args"]
    if not plan_.ok:
        return ToolResult.failure(f"LoRA not started: {plan_.reason}" +
                                  (f". Install (ask the user first): {'; '.join(plan_.install)}" if plan_.install else ""))
    from engine.domains.science.mlresearch.training.run_logging import refusal as log_refusal
    if log_refusal(facts["logs"]):
        return ToolResult.failure(f"LoRA not started: {log_refusal(facts['logs'])}")
    chat_model, room = await chat_room_mb(context.services)
    refusal = await tool._vram_refusal({"needed_mb": plan_.estimated_mb + room, "per_gpu_mb": plan_.estimated_mb,
                                        "chat_room_mb": room, "devices": getattr(plan_, "devices", None)}, context)
    if refusal:
        kept = f" (with {room:.0f} MB kept for the chat model {chat_model}, not loaded now)" if room else ""
        return ToolResult.failure(refusal + kept)
    disk = run_record.disk_refusal(root, plan_.estimated_disk_mb, facts["limits"]["disk_margin_mb"])
    if disk:
        return ToolResult.failure(f"LoRA not started: {disk}. Nothing of yours is deleted to make room.")
    name = _job(args.get("name") or f"lora_{facts['base'].name}")
    run_dir = root / f"{name[len(JOB_PREFIX):]}-{time.strftime('%Y%m%d_%H%M%S')}"
    run_dir.mkdir(parents=True)
    files.write_json(run_dir / files.RUN, {"status": files.WAITING, "reason": "handed to its supervisor"})   # seen at once
    command = [sys.executable, str(TRAIN_LORA), "--base-model", str(facts["base"]), "--data", str(facts["data"]),
               "--out", str(run_dir), "--python", facts["python"], "--rank", str(plan_.lora_rank), "--epochs",
               str(plan_.epochs), "--seed", str(plan_.seed),
               *(["--max-seq", str(int(args["max_seq"]))] if args.get("max_seq") else []),
               *(["--hyper", json.dumps(facts["hyper"], sort_keys=True)] if facts["hyper"] else []),
               *(["--log-to", facts["logs"]["to"]] if facts["logs"] else []),
               *(["--trust-remote-code"] if facts["trust_remote_code"] else []),               # UNS-23: approved only
               *[part for key in ("devices", "strategy") if args.get(key) for part in (f"--{key}", str(args[key]))],
               "--train"]                                               # PC-5.2: Devices only when chosen
    from engine.domains.science.mlresearch.training.job_status import run_status as job_record, total_steps

    job = job_handles.issue(run_dir, "start", estimated_mb=plan_.estimated_mb, total_steps=total_steps(
        facts["dataset"].train, plan_.batch_size, plan_.grad_accum, plan_.epochs))      # before the run can ask it
    several = (getattr(plan_, "distributed", None) or {}).get("nodes", 1) > 1          # PC-5.2
    await _launch(context, name, run_dir, command, [facts["base"], facts["data"]], facts["python"], several)
    limits = facts["limits"]
    structured = {"operation": "start", "handle": run_dir.name, **job, "name": name, "run_dir": str(run_dir),
                  "method": plan_.method, "rank": plan_.lora_rank, "estimated_mb": plan_.estimated_mb,
                  "estimated_disk_mb": plan_.estimated_disk_mb, "when": _when(context),
                  "record": _without_results(job_record(run_dir))}
    return ToolResult(structured=structured, output=
        f"LoRA run '{name}' (handle {run_dir.name}) handed to its supervisor: {plan_.method} rank {plan_.lora_rank}, "
        f"seq {plan_.seq_len}, batch {plan_.batch_size} x {plan_.grad_accum}, about {plan_.estimated_mb} MB of VRAM "
        f"and {plan_.estimated_disk_mb / 1024:.1f} GB of disk. {_when(context)}. Caps: "
        f"{limits['max_wall_s'] / 3600:.1f} h, {limits['max_energy_wh']:.0f} Wh"
        + (f", {limits['max_steps']} steps" if limits["max_steps"] else "") +
        "; heat guard on; a chat turn whose model needs the VRAM pauses it (checkpoint) and it resumes later. "
        f"Folder: {run_dir}. Check it with finetune_read status handle={run_dir.name} (or its job handle "
        f"{job['job']}, valid until {job['expires_at']}).")


def _without_results(row: dict) -> dict:
    return {key: value for key, value in row.items() if key != "results"}


async def resume(handle: str, context: ToolContext) -> ToolResult:
    from engine.domains.science.mlresearch import TRAIN_LORA, training_python
    from engine.domains.science.mlresearch.tools.train import JOB_PREFIX

    root = run_record.runs_root(_sandbox(context).settings)
    run_dir, refusal = run_dir_of(handle, context)
    if run_dir is None:
        return ToolResult.failure(refusal)
    name = run_dir.name
    exporting = await asyncio.to_thread(run_record.active_gpu_export, root)
    if exporting:
        return ToolResult.failure(f"{name} not resumed: {exporting['handle']} is {exporting['status']} (one GPU job "
                                  "at a time)")
    found = next((run for run in await asyncio.to_thread(run_record.resumable, root) if run["handle"] == name), None)
    if found is None:
        status = files.read_json(run_dir / files.RUN).get("status")
        return ToolResult.failure(f"{name} cannot be resumed: it is {status} (or has no checkpoint)")
    refusal = await asyncio.to_thread(run_record.dataset_refusal, run_dir)
    if refusal:
        return ToolResult.failure(f"{name} not resumed: {refusal}")
    (run_dir / files.STOP_REQUEST).unlink(missing_ok=True)          # an earlier stop asked is over: it resumes
    job = files.read_json(run_dir / files.PLAN)
    python = str(job.get("python") or training_python(_sandbox(context).settings))
    readable = [Path(job[key]) for key in ("base_model", "data_dir") if job.get(key)]
    issued = job_handles.issue(run_dir, "resume")                  # this resume is a new job (a new task)
    from engine.domains.science.mlresearch.training import kinds

    script = TRAIN_LORA if kinds.of_job(job) == kinds.LORA else TRAIN_LORA.with_name(kinds.SCRIPT)    # UNS-28
    await _launch(context, JOB_PREFIX + re.sub(r"[^\w-]+", "_", name)[:32], run_dir,
                  [sys.executable, str(script), "--resume", str(run_dir)], readable, python,
                  (job.get("distributed") or {}).get("nodes", 1) > 1)                      # PC-5.2
    checkpoint = files.latest_checkpoint(run_dir)
    return ToolResult(f"LoRA run {name} resumes from {checkpoint.name if checkpoint else 'its start'} "
                      f"(it stopped: {found.get('reason') or found.get('status')}). {_when(context)}. "
                      f"Job handle {issued['job']}, valid until {issued['expires_at']}.",
                      structured={"operation": "resume", "handle": name, **issued,
                                  "from_checkpoint": checkpoint.name if checkpoint else None, "when": _when(context)})


async def stop(handle: str, context: ToolContext) -> ToolResult:
    """The owner's stop: asked through stop_request.json; the supervisor has the worker checkpoint, then stops."""
    refusal = _owner_refusal(context)
    if refusal:
        return ToolResult.failure(f"not stopped: {refusal}")
    run_dir, refusal = run_dir_of(handle, context)
    if run_dir is None:
        return ToolResult.failure(refusal)
    name = run_dir.name
    status = files.read_json(run_dir / files.RUN).get("status") or files.WAITING
    if status not in files.ACTIVE:
        return ToolResult.failure(f"{name} is not running: it is {status}")
    files.write_json(run_dir / files.STOP_REQUEST, {"reason": "stopped by the owner", "at": time.time()})
    return ToolResult(f"Stop asked for {name}: it saves a checkpoint at its next step, then stops and frees the GPU; "
                      f"finetune_run resume handle={name} continues it.",
                      structured={"operation": "stop", "handle": name, "requested": True, "was": status})


def runs_list(context: ToolContext) -> list[dict]:
    """Every fine-tuning run, newest first: handle, status, reason, last checkpoint, resumable."""
    root = run_record.runs_root(_sandbox(context).settings)
    if not root.is_dir():
        return []
    resumable = {run["handle"] for run in run_record.resumable(root)}
    return [{"handle": run["handle"], "status": run.get("status") or files.WAITING, "reason": run.get("reason") or "",
             "last_checkpoint": (latest.name if (latest := files.latest_checkpoint(Path(run["run_dir"]))) else None),
             "resumable": run["handle"] in resumable} for run in run_record.runs(root)]


# --------------------------------------------------------------------------- #
# Status and listing
# --------------------------------------------------------------------------- #

def run_status(run_dir: Path) -> dict:
    """What finetune_read status (and ml_train status) shows of a run (training/job_status.py, I213 M3)."""
    from engine.domains.science.mlresearch.training.job_status import run_status as status_of

    return status_of(run_dir)


def resumable_lines(context: ToolContext) -> list[str]:
    root = run_record.runs_root(_sandbox(context).settings)
    if not root.is_dir():
        return []
    return [f"- resumable: {run['handle']} ({run.get('reason') or run.get('status')}; "
            f"last checkpoint {run.get('last_checkpoint') or '?'}): finetune_run resume handle={run['handle']}"
            for run in run_record.resumable(root)]
