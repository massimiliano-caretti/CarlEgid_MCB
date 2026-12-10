"""
UNS-4: a plan with the owner's own hyperparameters (engine/domains/science/mlresearch/training/hyperparams.py), used
by train_lora.plan_training only when overrides are given (without them the plan is exactly the one of before).

  apply(plan, hyper, env, hardware, model)   the overrides into the plan, or the reason they cannot run here
  suggestions(replan, plan, hyper, ...)      when the choices do not fit the memory (or force a shorter window
                                             than wanted): the nearest variant that fits, found by planning again
                                             (a lower rank, no DoRA, the default modules), and the gradient
                                             accumulation that keeps the plan's effective batch
  parse_hyper(text) / record_config(...)     train_lora.py's --hyper JSON, and <run>/run_config.yaml of every run
  log_facts(target, python, versions)        UNS-10: the run's training logs and what is missing to write them
  remote_code(base, approvals)               UNS-23: the job's trust_remote_code, only with the owner's active
                                             approval of the base model's exact repository + commit
  recheck_remote_code(run_dir, job)          UNS-23: a resume turns it off when that approval was revoked meanwhile
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Callable

from engine.domains.science.mlresearch.training import hyperparams, run_config, run_logging

MIN_RANK = 4
MAX_SUGGESTIONS = 2


# --------------------------------------------------------------------------- #
# Overrides into the plan
# --------------------------------------------------------------------------- #

def _has_safetensors(model: Any) -> bool:
    folder = Path(str(getattr(model, "path", "") or ""))
    return folder.is_dir() and any(folder.glob("*.safetensors"))


def apply(plan: Any, hyper: dict, env: Any, hardware: Any, model: Any, wanted: int = 0,
          options: Any = None) -> None:
    """Sets the overridden plan values; a usable plan that cannot take them is refused with the reason (wanted: the
    tokens per example the plan tries to keep, for FEAT-14's full fine-tuning plan)."""
    plan.lora_alpha = int(hyper.get("lora_alpha", plan.lora_alpha))
    plan.learning_rate = float(hyper.get("learning_rate", plan.learning_rate))
    if "optimizer" in hyper:
        plan.optim = "" if hyper["optimizer"] == "default" else hyper["optimizer"]
    if plan.ok and "gradient_accumulation" in hyper:
        plan.grad_accum = int(hyper["gradient_accumulation"])
    if not plan.ok:
        return
    refusal = hyperparams.compatibility(hyper, plan.method, plan.backend, getattr(env, "packages", {}) or {},
                                        hardware.accelerator or "cpu",
                                        _has_safetensors(model) if hyper.get("loftq") else True)
    if not refusal and (hyper.get("compute_dtype") or hyper.get("lora_init")):   # FEAT-16 (lora_variants.py)
        from lora_variants import adjust as adjust_variants
        refusal = adjust_variants(plan, hyper, model)
    if refusal:
        plan.ok, plan.reason = False, refusal
    elif hyper.get("objective") == "cpt":                # FEAT-12: full windows of raw text (lora_cpt.py)
        plan.packing = False
        plan.notes = [*getattr(plan, "notes", []), "Continued pre-training: the text in full windows of the "
                      "sequence length, every token learned (no chat template)"]
    elif hyper.get("objective") == "grpo":               # FEAT-11: groups of answers scored by checks (lora_grpo.py)
        from lora_grpo import adjust_plan as grpo_plan

        adjusted = grpo_plan(plan.__dict__, bool(hyper.get("full_finetune")), getattr(options, "grpo_rollout", "off"))
        kept = {"learning_rate"} & set(hyper) | ({"grad_accum"} if "gradient_accumulation" in hyper else set())
        note = adjusted.pop("grpo_rollout_note", "")
        plan.__dict__.update({key: value for key, value in adjusted.items() if key not in kept})
        plan.notes = [*getattr(plan, "notes", []), f"GRPO: {adjusted['grpo_generations']} answers per prompt written "
                      f"and scored at every step (up to {adjusted['grpo_max_new']} new tokens each): slower steps",
                      *([note] if note else [])]
    elif hyper.get("objective") == "kto":                # FEAT-13: single answers, a reference pass (lora_prefs.py)
        plan.packing, plan.chunked_loss = False, False
        if "learning_rate" not in hyper:
            plan.learning_rate = min(plan.learning_rate, 5e-5)
    elif hyper.get("objective") in ("dpo", "orpo", "simpo"):   # FEAT-9 / FEAT-13: two sequences per pair
        from lora_dpo import DEFAULT_BETA, adjust_plan

        adjusted = adjust_plan(plan.__dict__, hyper.get("dpo_beta", DEFAULT_BETA))
        kept = {"learning_rate"} & set(hyper) | ({"grad_accum"} if "gradient_accumulation" in hyper else set())
        plan.__dict__.update({key: value for key, value in adjusted.items()
                              if key in ("batch_size", "grad_accum", "learning_rate", "packing", "chunked_loss")
                              and key not in kept})
        plan.notes = [*getattr(plan, "notes", []), "DPO: half the batch, twice the accumulation (two sequences per "
                      "pair); the reference is the base with the adapter off (no second copy)"]
    if plan.ok and hyper.get("full_finetune"):           # FEAT-14: every weight trained (lora_full.py)
        from lora_full import adjust as full_plan

        full_plan(plan, hyper, model, wanted or plan.seq_len, getattr(env, "packages", {}) or {})


# --------------------------------------------------------------------------- #
# Suggestions that fit
# --------------------------------------------------------------------------- #

def plan_record(plan: Any) -> dict:
    """The plan as the job keeps it: its fields, and the values the objectives add beside them (FEAT-11 GRPO's
    grpo_* keys: the group, the answer length, the KL weight, the rollout backend), which asdict() would drop."""
    from dataclasses import asdict

    return {**asdict(plan), **{key: value for key, value in vars(plan).items() if key.startswith("grpo_")}}


def _variants(rank: int, hyper: dict) -> list[tuple[str, int, dict]]:
    """(label, rank, overrides) to try, lightest change first."""
    found = []
    if hyper.get("use_dora"):
        found.append(("without DoRA", rank, {k: v for k, v in hyper.items() if k != "use_dora"}))
    if hyper.get("target_modules") not in (None, hyperparams.ALL_LINEAR):
        found.append(("target_modules all-linear", rank, {k: v for k, v in hyper.items() if k != "target_modules"}))
    lower = rank // 2
    while lower >= MIN_RANK:
        found.append((f"rank {lower}", lower, hyper))
        lower //= 2
    return found


def suggestions(replan: Callable[[int, dict], Any], plan: Any, hyper: dict, rank: int, wanted: int,
                effective_batch: int) -> list[str]:
    """Notes ("fit: ...") for a plan that did not fit, cut the examples, or shrank the effective batch."""
    notes = []
    if hyper.get("full_finetune"):                       # FEAT-14: the refusal names the way out (LoRA, layers)
        return notes
    out_of_memory = not plan.ok and plan.reason.startswith("not enough VRAM")
    cut = plan.ok and plan.seq_len < wanted
    if out_of_memory or cut:
        for label, variant_rank, variant in _variants(rank, hyper):
            other = replan(variant_rank, variant)
            if out_of_memory and other.ok:
                notes.append(f"fit: {label} fits ({other.method}, {other.seq_len} tokens, batch {other.batch_size}, "
                             f"about {other.estimated_mb} MB)")
            elif cut and other.ok and other.seq_len > plan.seq_len:
                notes.append(f"fit: {label} keeps {other.seq_len} tokens per example (now {plan.seq_len})")
            if len(notes) >= MAX_SUGGESTIONS:
                break
        if out_of_memory and not notes:
            notes.append("fit: none of a lower rank, no DoRA or the default modules fits; use a smaller base model")
    if plan.ok and "gradient_accumulation" in hyper and plan.batch_size * plan.grad_accum < effective_batch:
        notes.append(f"fit: batch {plan.batch_size} x {plan.grad_accum} accumulation = "
                     f"{plan.batch_size * plan.grad_accum} examples per step (the plan's own: {effective_batch}); "
                     f"gradient_accumulation {math.ceil(effective_batch / plan.batch_size)} keeps it")
    return notes


# --------------------------------------------------------------------------- #
# The command line's overrides and the run's configuration record
# --------------------------------------------------------------------------- #

def parse_hyper(text: str) -> dict:
    """--hyper's JSON object, validated; ValueError with the reason."""
    try:
        return hyperparams.validate(json.loads(text))
    except json.JSONDecodeError as exc:
        raise ValueError(f"--hyper: not a JSON object ({exc})") from None


def log_facts(target: str, python: str | None, versions: Callable[[str, tuple], dict]) -> dict:
    """UNS-10: {} for none; else the choice, its folder and the packages missing in the training Python."""
    target = run_logging.validate(target)
    if target == run_logging.NONE:
        return {}
    names = run_logging.package_names(target)
    return run_logging.check(target, python, versions(python, names) if python else {})


def log_refusal(logs: dict) -> str:
    """UNS-10: why the run's logs cannot be written here ("" = they can, or none were chosen)."""
    return run_logging.refusal(logs)


def record_config(run_dir: Path, job: dict, max_seq: int) -> Path:
    """<run>/run_config.yaml: the run's exact configuration (every hyperparameter resolved), reloadable as it is."""
    plan = job["plan"]
    return run_config.record(run_dir, {"base_model": job["base_model"], "data": job["data_dir"],
                                       "rank": plan["lora_rank"], "epochs": plan["epochs"],
                                       "max_seq": int(max_seq or 0), "seed": plan["seed"],
                                       **({"log_to": job["logging"]["to"]} if job.get("logging") else {}),
                                       **_devices(job), **hyperparams.resolved(plan, job.get("hyper") or {})})


def _devices(job: dict) -> dict:
    """PC-5.2: a run over several processes records its Devices choice (one process: nothing, the record of before)."""
    layout, world = job.get("distributed") or {}, int(job["plan"].get("world_size") or 1)
    if int(layout.get("nodes") or 1) > 1:
        return {"devices": "machines"}
    if world > 1:
        return {"devices": "all_gpus", **({"strategy": "fsdp"} if layout.get("strategy") == "fsdp" else {})}
    return {}


# --------------------------------------------------------------------------- #
# UNS-23: the base model's own code (security/model_scan)
# --------------------------------------------------------------------------- #

def approvals_root(settings: Any) -> Path:
    """Where the owner's trust_remote_code approvals are stored (tools/lora.py remote_code_approvals)."""
    return Path(settings.paths.data_dir) / "model_hub"


def remote_code(base: Path, approvals: Path) -> tuple[dict, str]:
    """({"trust_remote_code": True, "remote_code_approvals": approvals}, "") for the job when the base model's
    configuration asks for its own code and the owner approved its exact repository + commit; else ({}, why not)."""
    from engine.security.model_scan import remote_code_trusted

    if remote_code_trusted(base, approvals):
        return {"trust_remote_code": True, "remote_code_approvals": str(approvals)}, ""
    return {}, ("--trust-remote-code needs the owner's active approval of this base model's exact repository + "
                "commit (Model Hub > model code), and a configuration that asks for its own code (auto_map)")


def recheck_remote_code(run_dir: Path, job: dict) -> dict:
    """A resumed run keeps trust_remote_code only while its approval is active (revoked: off, plan.json rewritten;
    the model then does not load, as the owner asked)."""
    if job.get("trust_remote_code") is not True:
        return job
    from engine.security.model_scan import remote_code_trusted

    if remote_code_trusted(job.get("base_model") or "", job.get("remote_code_approvals")):
        return job
    job = {**job, "trust_remote_code": False}
    (Path(run_dir) / "plan.json").write_text(json.dumps(job, indent=1), encoding="utf-8")
    print("trust_remote_code is off: the approval of this base model's code was revoked", flush=True)
    return job
