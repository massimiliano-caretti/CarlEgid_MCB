"""
finetune_read plan / finetune_run start of an embedding, voice or image run (tools/lora.py hands them here by args.kind).

The start keeps every check of a LoRA start, in the same order: owner only and one GPU job at a time (lora.start,
before it hands over), a plan that can run (or the refusal with the install command, never run), the VRAM of the plan
plus the chat model's room, the disk estimate plus the margin. The run then lives in its own folder under the same
runs root, with plan.json written here (the job: kind, plan, model, data, limits, python, hardware) and the
supervisor started as `scripts/training/train_kinds.py --supervise <run>` in the chat's sandboxed background shell,
with the engine's preemptible GPU lease (lora._launch): heat guard, time / energy / step caps, a chat turn that needs
the VRAM pauses it at a checkpoint, finetune_run stop / resume as for LoRA.
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path
from typing import Any

from engine.domains.science.mlresearch.training import job_handles, run_config, run_record
from engine.domains.science.mlresearch.training import run_files as files
from engine.domains.science.mlresearch.training.kinds import EMBEDDING, IMAGE, SCRIPT, VOICE, kind_facts
from engine.tools.framework.base import ToolContext, ToolResult

WHAT = {EMBEDDING: "embedding model", VOICE: "voice", IMAGE: "image adapter"}


def script() -> Path:
    from engine.domains.science.mlresearch import PROJECT_ROOT

    return PROJECT_ROOT / "scripts" / "training" / SCRIPT


def _path_of(context: ToolContext):
    from engine.domains.science.mlresearch.tools.common import _existing

    return lambda raw, what: _existing(raw, context, what)


def _settings(context: ToolContext) -> Any:
    from engine.domains.science.mlresearch.tools.lora import _sandbox

    return _sandbox(context).settings


def _public(found: dict) -> dict:
    """The plan's answer: what was found, the plan, the limits (never the helpers' objects)."""
    return {"kind": found["plan"]["kind"], "plan": found["plan"], "model": found["model"], "dataset": found["dataset"],
            "hardware": found["hardware"], "python": found["python"], "packages": found["packages"],
            "limits": found["limits"], "hyper": found["hyper"],
            "report": {"basis": "estimate", "note": "memory and disk are estimates until a run on this computer "
                                                   "measures them (finetune_read status: memory_mb.peak_vram)"}}


async def plan(kind: str, args: dict, context: ToolContext) -> ToolResult:
    from engine.domains.science.mlresearch.tools.common import _result

    found = await kind_facts.facts(kind, args, _settings(context), _path_of(context))
    data = _public(found)
    result = _result(f"finetune_read plan ({kind})", data)
    result.structured = {"operation": "plan", **data}
    return result


def _refusal(plan: dict) -> str:
    text = f"{plan['kind']} run not started: {plan['reason']}"
    return text + (f". Install (ask the user first): {'; '.join(plan['install'])}" if plan.get("install") else "")


def _job(kind: str, found: dict, run_dir: Path, args: dict, context: ToolContext) -> dict:
    from engine.domains.science.mlresearch import PROJECT_ROOT

    job = {"kind": kind, "plan": found["plan"], "model": found["model"], "base_model": str(found["base"]),
           "data_dir": str(Path(found["data"]).resolve()), "out_dir": str(run_dir), "python": found["python"],
           "seed": found["plan"]["seed"], "limits": found["limits"], "project": str(PROJECT_ROOT),
           "hardware": found["hardware"], "dataset": found["dataset"]}
    if found["hyper"]:
        job["hyper"] = found["hyper"]
    if kind == IMAGE:
        job["name"] = Path(run_dir).name.split("-")[0] or "image"
    if kind == VOICE:
        job["voice"] = {"name": _voice_name(args, found), "consent": found["plan"]["consent"],
                        "declared_by": context.user_id, "declared_at": time.time(),
                        "language": found["plan"]["espeak_voice"]}
    return job


def _voice_name(args: dict, found: dict) -> str:
    from engine.tools.media.voices import voice_name

    return voice_name(str(args.get("voice_name") or args.get("name") or Path(str(found["base"])).stem)) or "voice"


async def start(tool: Any, kind: str, args: dict, context: ToolContext) -> ToolResult:
    """The supervised start of an embedding / voice run (the owner and GPU checks were made by lora.start)."""
    from engine.domains.science.mlresearch.tools.lora import _launch, _sandbox, _when
    from engine.domains.science.mlresearch.tools.train import JOB_PREFIX, _job as job_name
    from engine.domains.science.mlresearch.training.lease_keeper import chat_room_mb

    found = await kind_facts.facts(kind, args, _settings(context), _path_of(context))
    plan_ = found["plan"]
    if not plan_["ok"]:
        return ToolResult.failure(_refusal(plan_))
    chat_model, room = await chat_room_mb(context.services)
    refusal = await tool._vram_refusal({"needed_mb": plan_["estimated_mb"] + room}, context)
    if refusal:
        return ToolResult.failure(refusal + (f" (with {room:.0f} MB kept for the chat model {chat_model})" if room
                                             else ""))
    root = run_record.runs_root(_sandbox(context).settings)
    disk = run_record.disk_refusal(root, plan_["estimated_disk_mb"], found["limits"]["disk_margin_mb"])
    if disk:
        return ToolResult.failure(f"{kind} run not started: {disk}. Nothing of yours is deleted to make room.")
    name = job_name(args.get("name") or f"{kind}_{Path(str(found['base'])).stem}")
    run_dir = root / f"{name[len(JOB_PREFIX):]}-{time.strftime('%Y%m%d_%H%M%S')}"
    run_dir.mkdir(parents=True)
    files.write_json(run_dir / files.RUN, {"status": files.WAITING, "reason": "handed to its supervisor"})
    job = _job(kind, found, run_dir, args, context)
    files.write_json(run_dir / files.PLAN, job)
    await asyncio.to_thread(run_config.record, run_dir, {**found["args"], "kind": kind})
    issued = job_handles.issue(run_dir, "start", estimated_mb=plan_["estimated_mb"],
                               total_steps=plan_.get("total_steps"))
    readable = [Path(str(found["base"])), Path(found["data"])]
    await _launch(context, name, run_dir, [sys.executable, str(script()), "--supervise", str(run_dir)], readable,
                  str(found["python"]))
    limits = found["limits"]
    structured = {"operation": "start", "handle": run_dir.name, **issued, "name": name, "run_dir": str(run_dir),
                  "kind": kind, "method": plan_["method"], "estimated_mb": plan_["estimated_mb"],
                  "estimated_disk_mb": plan_["estimated_disk_mb"], "when": _when(context),
                  "record": {"status": files.WAITING, "kind": kind}}
    return ToolResult(structured=structured, output=(
        f"{kind.capitalize()} run '{name}' (handle {run_dir.name}) handed to its supervisor: {plan_['method']}, "
        f"batch {plan_['batch_size']}, about {plan_['estimated_mb']} MB of memory and "
        f"{plan_['estimated_disk_mb'] / 1024:.1f} GB of disk. {_when(context)}. Caps: "
        f"{limits['max_wall_s'] / 3600:.1f} h, {limits['max_energy_wh']:.0f} Wh; heat guard on; a chat turn that "
        f"needs the VRAM pauses it at a checkpoint. The trained {WHAT[kind]} is never put to use by itself: "
        f"finetune_run export handle={run_dir.name} says how. Job handle {issued['job']}, valid until "
        f"{issued['expires_at']}."))
