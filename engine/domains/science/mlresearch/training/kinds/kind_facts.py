"""
The facts and the plan of an embedding or voice run (finetune_read plan / finetune_run start with args.kind): the
same helpers as the LoRA plan (scripts/training/train_lora.py: the training Python, its packages read from the
filesystem, the hardware through that Python's torch, the dataset sample read), the kind's own planner, and the run's
limits (the supervisor's caps).

Only the LoRA settings that mean something for the kind are taken (KIND_HYPER); any other one is refused by name, so
a configuration never trains with a value it silently ignored.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from engine.domains.science.mlresearch.training import hyperparams, run_record
from engine.domains.science.mlresearch.training.kinds import EMBEDDING, IMAGE, VOICE
from engine.domains.science.mlresearch.training.kinds import embedding_plan, pairs, voice_data, voice_plan

KIND_HYPER = {EMBEDDING: ("learning_rate", "warmup_ratio", "weight_decay", "max_grad_norm"),
              VOICE: ("learning_rate",), IMAGE: ("learning_rate", "weight_decay", "max_grad_norm")}


def hyper_of(kind: str, args: dict) -> dict:
    """The overrides a run of this kind uses; ValueError naming the LoRA-only ones it was given."""
    hyper = hyperparams.of_arguments(args)
    foreign = sorted(set(hyper) - set(KIND_HYPER[kind]))
    if foreign:
        raise ValueError(f"{', '.join(foreign)}: LoRA settings, not used by a {kind} run (leave them empty)")
    return hyper


def voice_python(settings: Any, found: str | None) -> str | None:
    """mlresearch.training_voice_python, else the training Python the LoRA plan found."""
    from engine.domains.science.mlresearch import ml_settings

    configured = str(getattr(ml_settings(settings), "training_voice_python", "") or "").strip()
    return str(Path(configured).expanduser()) if configured else found


def piper_site(lora: Any, python: str | None) -> Path | None:
    """The site-packages of that Python that holds piper (None: not installed there)."""
    if not python:
        return None
    return next((site for site in lora._site_packages(Path(python)) if (site / "piper").is_dir()), None)


async def facts(kind: str, args: dict, settings: Any, path_of) -> dict:
    """{"plan", "model", "dataset", "hardware", "python", "base", "data", "limits", "hyper", "args"} of the run;
    path_of(raw, what) resolves a path argument as the chat's tools do (ValueError when it does not exist)."""
    from engine.domains.science.mlresearch import load_train_lora, ml_settings, training_python

    ml = ml_settings(settings)
    hyper = hyper_of(kind, args)
    data = path_of(args.get("data"), "data folder")
    seed = int(args.get("seed") if args.get("seed") is not None else 42)
    keep = int(ml.training_keep_checkpoints)
    lora = await asyncio.to_thread(load_train_lora)
    env = await asyncio.to_thread(lora.detect_env, training_python(settings))
    if kind == EMBEDDING:
        base = path_of(args.get("base_model"), "embedding model folder")
        model = await asyncio.to_thread(embedding_plan.read_encoder, base)
        python = env.python
        packages = await asyncio.to_thread(lora.package_versions, python, (*embedding_plan.REQUIRED, "peft")) \
            if python else {}
        hardware = (await asyncio.to_thread(lora.detect_hardware, python or training_python(settings))).to_dict()
        dataset = await asyncio.to_thread(pairs.facts, data, seed)
        plan = embedding_plan.plan(model, dataset, hardware, python, packages, epochs=int(args.get("epochs") or 1),
                                   max_tokens=int(args.get("max_seq") or 0), seed=seed, keep_checkpoints=keep,
                                   overhead_mb=float(ml.overhead_mb), learning_rate=hyper.get("learning_rate"))
        output_mb = model["params_m"] * 4
        if plan["ok"] and (Path(data) / "manifest.json").is_file():     # an import of the owner's rows: read first
            unread = lora.sample_unread(Path(data))
            if unread:
                plan.update(ok=False, reason=unread)
    elif kind == IMAGE:                                      # FEAT-15: a LoRA of a diffusion UNet or transformer
        from engine.domains.science.mlresearch.training.kinds import image_data, image_plan

        base = path_of(args.get("base_model"), "diffusers model folder (model_index.json)")
        model = await asyncio.to_thread(image_data.read_pipeline, base)
        python = env.python
        packages = await asyncio.to_thread(lora.package_versions, python,
                                           (*image_plan.REQUIRED, *image_plan.OPTIONAL)) if python else {}
        hardware = (await asyncio.to_thread(lora.detect_hardware, python or training_python(settings))).to_dict()
        dataset = await asyncio.to_thread(image_data.facts, data, model["media"])
        plan = image_plan.plan(model, dataset, hardware, python, packages, epochs=int(args.get("epochs") or 0),
                               rank=int(args.get("rank") or image_plan.DEFAULT_RANK), seed=seed,
                               keep_checkpoints=keep, overhead_mb=float(ml.overhead_mb),
                               learning_rate=hyper.get("learning_rate"), allowed=image_plan.allowed_families(ml))
        output_mb = max(50.0, plan["estimated_disk_mb"] / 2)
    else:
        base, why = voice_plan.base_checkpoint(args.get("base_model") and path_of(args.get("base_model"),
                                                                                    "voice checkpoint"))
        python = voice_python(settings, env.python)
        packages = await asyncio.to_thread(lora.package_versions, python, voice_plan.REQUIRED) if python else {}
        site = piper_site(lora, python)
        hardware = (await asyncio.to_thread(lora.detect_hardware, python or training_python(settings))).to_dict()
        dataset = await asyncio.to_thread(voice_data.facts, data)
        model = {"path": str(base) if base else "", "engine": voice_plan.PIPER}
        plan = voice_plan.plan(dataset, hardware, python, packages, voice_plan.monotonic_built(site),
                               consent=args.get("consent"), base=base, base_reason=why,
                               epochs=int(args.get("epochs") or 0), seed=seed, keep_checkpoints=keep,
                               language=str(args.get("voice_language") or "").strip(),
                               learning_rate=hyper.get("learning_rate"))
        output_mb = voice_plan.VOICE_MB
    limits = run_record.limits_of(settings, output_mb)
    return {"plan": plan, "model": model, "dataset": dataset, "hardware": hardware, "python": python,
            "packages": packages, "base": base, "data": data, "limits": limits, "hyper": hyper, "args": args}
