"""
CA-6: a LlamaFactory training recipe (the YAML of its examples/train_lora/*.yaml: model, method, dataset, output and
train keys) read as CarlEgid's own training configuration: train_lora.py --recipe FILE.yaml. A clean-room reading of
the keys LlamaFactory documents (PyYAML only); nothing of LlamaFactory is imported or run.

  read(path)                     (the YAML mapping, its sha256); ValueError when it is not a mapping of keys
  translate(recipe, folder)      the keys onto train_lora's arguments, the UNS-4 hyperparameters, the data import and
                                 the plan's batch / precision / steps; every other key listed as not used, with the
                                 reason (never dropped silently); ValueError for what CarlEgid does not train this
                                 way, naming CarlEgid's own way when it has one
  apply(args, parser, argv, settings)  the recipe into the arguments (a flag given on the command line wins; --hyper
                                 wins key by key), its data imported and checked against the held-out sets
                                 (lora_recipe_data.py), the run folder named from output_dir
  adjust(plan, args, data)       after planning: the recipe's batch, precision and max_steps, and its notes
  job_fields(args, plan)         the run manifest's "recipe" part (plan.json): provenance, split, template,
                                 transforms, held-out exclusions, what was mapped and what was not used

What maps (a key absent keeps CarlEgid's own default; a null value counts as absent):
  model_name_or_path             --base-model (a local folder, relative to the recipe first; a hub name is never
                                 downloaded: the plan says how to get it)
  stage sft                      the plan; pt / dpo / kto / ppo / rm are refused with CarlEgid's objective
  finetuning_type lora | full    LoRA, or full_finetune (freeze: refused, full_finetune + layers is CarlEgid's)
  quantization_bit 4 | 8         quantization nf4_dq (quantization_type fp4: fp4_dq; double_quantization false: no
                                 _dq) or int8; quantization_method bitsandbytes only
  lora_rank, lora_alpha, lora_dropout, lora_target (all = all-linear), use_dora, use_rslora
  dataset, dataset_dir, max_samples, val_size, seed      the dataset_info.json import (dataset_import/llamafactory.py)
  template                       recorded: CarlEgid renders with the base model's own chat template
  cutoff_len                     --max-seq (the examples are cut there; the plan cuts shorter when memory needs it)
  learning_rate, lr_scheduler_type, warmup_ratio, weight_decay, max_grad_norm, optim, gradient_accumulation_steps
  num_train_epochs / max_steps   --epochs (a fraction rounded up; max_steps: the whole epochs that cover it)
  per_device_train_batch_size    the plan's batch when it fits, else the plan's with the accumulation that keeps it
  bf16 / fp16                    the precision, when the GPU has it
  output_dir                     the run folder <training>/lora/<output_dir as one name>: never anywhere else
  report_to                      --log-to (tensorboard; wandb offline)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

MAX_BYTES = 256 * 1024
STAGES = {
    "pt": "continued pre-training is CarlEgid's objective cpt (--hyper '{\"objective\": \"cpt\"}' on {\"text\"} rows)",
    "dpo": "preference pairs train with CarlEgid's objective dpo (or orpo / simpo): --hyper '{\"objective\": \"dpo\"}' "
           "on a pair file {prompt, chosen, rejected} (Training page > Parameters > Objective)",
    "kto": "CarlEgid's objective kto: --hyper '{\"objective\": \"kto\"}' on rows with a good / bad label",
    "ppo": "no PPO with a reward model: CarlEgid's on-policy objective is grpo (answers scored by checks)",
    "rm": "no reward-model training in CarlEgid",
}
UNUSED = {
    "do_train": "implied: --train starts the run", "do_eval": "the validation split is evaluated every epoch",
    "do_predict": "no prediction pass: compare runs on the coding bench", "eval_dataset": "the validation split "
    "comes from val_size", "per_device_eval_batch_size": "the plan's batch", "eval_strategy": "every epoch",
    "eval_steps": "every epoch", "trust_remote_code": "pass --trust-remote-code (the owner's approval of the code)",
    "overwrite_cache": "the import is cached by content and options", "preprocessing_num_workers": "the import "
    "streams the rows", "dataloader_num_workers": "the worker's own", "logging_steps": "every step is logged",
    "save_steps": "checkpoints follow mlresearch.training_* limits", "plot_loss": "the Training page charts the loss",
    "overwrite_output_dir": "a run folder is never overwritten", "save_only_model": "checkpoints keep the optimizer",
    "ddp_timeout": "CarlEgid's DDP has its own", "resume_from_checkpoint": "use --resume RUN_DIR",
    "adapter_name_or_path": "a recipe starts a new adapter (--resume continues a run)", "warmup_steps": "use "
    "warmup_ratio", "flash_attn": "the backend chooses the attention", "packing": "the backend chooses packing",
}
SCHEDULERS = {"cosine_with_min_lr": "cosine"}          # LlamaFactory's names that differ from the Trainer's


def _number(key: str, value: Any, kind: type = float, low: float | None = None, high: float | None = None):
    if isinstance(value, bool):
        raise ValueError(f"{key}: a number, not {value!r}")
    try:
        number = float(value)                          # YAML reads 1e-4 (without a dot) as a text
    except (TypeError, ValueError):
        raise ValueError(f"{key}: a number, not {value!r}") from None
    if kind is int and number != int(number):
        raise ValueError(f"{key}: a whole number, not {value!r}")
    if (low is not None and number < low) or (high is not None and number > high):
        raise ValueError(f"{key}: {value!r} is outside {low} .. {high}")
    return int(number) if kind is int else number


def _flag(key: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{key}: true or false, not {value!r}")
    return value


def _names(value: Any) -> list[str]:
    parts = value if isinstance(value, (list, tuple)) else str(value).split(",")
    return [str(part).strip() for part in parts if str(part).strip()]


def read(path: str | Path) -> tuple[dict, str]:
    """(the recipe's mapping, the sha256 of its bytes)."""
    import yaml

    file = Path(path).expanduser()
    try:
        raw = file.read_bytes()
    except OSError as exc:
        raise ValueError(f"cannot read it ({exc.strerror or exc})") from None
    if len(raw) > MAX_BYTES:
        raise ValueError(f"{len(raw)} bytes: a recipe is at most {MAX_BYTES}")
    try:
        recipe = yaml.safe_load(raw.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ValueError(f"not a YAML file ({str(exc).splitlines()[0]})") from None
    if not isinstance(recipe, dict) or not all(isinstance(key, str) for key in recipe):
        raise ValueError("a recipe is a YAML mapping of LlamaFactory's keys")
    return recipe, hashlib.sha256(raw).hexdigest()


def _local(folder: Path, value: str) -> str:
    """A relative path that exists next to the recipe, else the value as written (a hub name stays a name)."""
    path = Path(value).expanduser()
    return str((folder / path).resolve()) if not path.is_absolute() and (folder / path).exists() else str(path)


def _quantization(recipe: dict) -> str:
    method = str(recipe.get("quantization_method") or "bitsandbytes").lower()
    if method not in ("bitsandbytes", "bnb"):
        raise ValueError(f"quantization_method {method}: CarlEgid quantises the base with bitsandbytes only")
    bits = _number("quantization_bit", recipe["quantization_bit"], int)
    if bits == 8:
        return "int8"
    if bits != 4:
        raise ValueError(f"quantization_bit {bits}: 4 (NF4 / FP4) or 8 (int8) with bitsandbytes")
    kind = str(recipe.get("quantization_type") or "nf4").lower()
    if kind not in ("nf4", "fp4"):
        raise ValueError(f"quantization_type {kind}: nf4 or fp4")
    double = recipe.get("double_quantization")
    return kind + ("_dq" if double is None or _flag("double_quantization", double) else "")


def _log_to(value: Any) -> tuple[str, list[str]]:
    """report_to -> (--log-to, the names CarlEgid does not write)."""
    names = {name.lower() for name in _names(value)} - {"none"}
    known = {"tensorboard", "wandb"} & names
    target = "both" if len(known) == 2 else "tensorboard" if "tensorboard" in known else \
        "wandb_offline" if known else "none"
    return target, sorted(names - known)


def translate(recipe: dict, folder: Path) -> dict:
    """The recipe as {"args", "hyper", "data", "plan", "output_dir", "mapped", "unused", "notes"}."""
    from engine.domains.science.mlresearch.training import hyperparams

    recipe = {key: value for key, value in recipe.items() if value is not None}
    stage = str(recipe.get("stage") or "sft").lower()
    if stage != "sft":
        raise ValueError(f"stage {stage}: a recipe trains sft only; "
                         + STAGES.get(stage, "not a stage LlamaFactory documents"))
    args: dict[str, Any] = {}
    hyper: dict[str, Any] = {}
    plan: dict[str, Any] = {}
    notes: list[str] = []
    unused: dict[str, str] = {}
    data = {"datasets": [], "dataset_dir": "", "val_size": 0.1, "seed": 42, "max_samples": None, "cutoff_len": 0,
            "template": ""}
    kind = str(recipe.get("finetuning_type") or "lora").lower()
    if kind == "full":
        hyper["full_finetune"] = True
    elif kind == "freeze":
        raise ValueError("finetuning_type freeze: CarlEgid trains chosen layers whole with --hyper "
                         "'{\"full_finetune\": true, \"layers\": \"20-27\"}' (Training page > Parameters)")
    elif kind != "lora":
        raise ValueError(f"finetuning_type {kind}: lora (qlora with quantization_bit) or full")
    if "quantization_bit" in recipe:
        hyper["quantization"] = _quantization(recipe)
    for key, value in recipe.items():
        if key in ("stage", "finetuning_type", "quantization_bit", "quantization_method", "quantization_type",
                   "double_quantization"):
            continue
        if key == "model_name_or_path":
            args["base_model"] = _local(folder, str(value))
        elif key == "lora_rank":
            args["rank"] = _number(key, value, int, 1, 1024)
        elif key in ("lora_alpha", "lora_dropout", "learning_rate", "warmup_ratio", "weight_decay", "max_grad_norm"):
            hyper[key] = _number(key, value)
        elif key == "lora_target":
            names = _names(value)
            hyper["target_modules"] = hyperparams.ALL_LINEAR if names in (["all"], [hyperparams.ALL_LINEAR]) else names
        elif key in ("use_dora", "use_rslora"):
            hyper[key] = _flag(key, value)
        elif key == "gradient_accumulation_steps":
            hyper["gradient_accumulation"] = _number(key, value, int, 1)
        elif key == "lr_scheduler_type":
            hyper["lr_scheduler"] = SCHEDULERS.get(str(value), str(value))
        elif key == "optim":
            hyper["optimizer"] = str(value)
        elif key == "dataset":
            data["datasets"] = _names(value)
        elif key == "dataset_dir":
            if str(value).upper() == "ONLINE":
                raise ValueError("dataset_dir ONLINE: nothing is downloaded; put the files and dataset_info.json in "
                                 "a local folder")
            data["dataset_dir"] = str(value)
        elif key == "val_size":
            data["val_size"] = _number(key, value, float, 0, 0.5)
        elif key == "seed":
            args["seed"] = data["seed"] = _number(key, value, int, 0)
        elif key == "max_samples":
            data["max_samples"] = _number(key, value, int, 1)
        elif key == "cutoff_len":
            args["max_seq"] = data["cutoff_len"] = _number(key, value, int, 16)
        elif key == "template":
            data["template"] = str(value)
        elif key == "num_train_epochs":
            epochs = _number(key, value, float, 0.0)
            args["epochs"] = max(1, math.ceil(epochs))
            if epochs != args["epochs"]:
                notes.append(f"num_train_epochs {epochs:g}: {args['epochs']} whole epochs (CarlEgid trains whole ones)")
        elif key == "max_steps":
            if _number(key, value, int) > 0:
                plan["max_steps"] = _number(key, value, int)
        elif key == "per_device_train_batch_size":
            plan["batch_size"] = _number(key, value, int, 1, 1024)
        elif key in ("bf16", "fp16"):
            if _flag(key, value):
                if plan.get("dtype"):
                    raise ValueError("bf16 and fp16 are both true: one precision")
                plan["dtype"] = key
        elif key == "output_dir":
            plan["output_dir"] = str(value)
        elif key == "report_to":
            args["log_to"], others = _log_to(value)
            if others:
                unused["report_to"] = f"{', '.join(others)}: CarlEgid writes TensorBoard or W&B offline only"
            if "wandb" in str(value):
                notes.append("report_to wandb: W&B offline (nothing is sent)")
        else:
            unused[key] = UNUSED.get(key, "not a setting CarlEgid's training reads")
    if hyper:
        try:
            hyper = hyperparams.validate(hyper)
        except ValueError as exc:
            raise ValueError(f"the recipe's hyperparameters: {exc}") from None
    if not data["datasets"]:
        notes.append("no dataset in the recipe: --data (or the trajectories) is used")
    if data["datasets"] and not data["dataset_dir"]:
        data["dataset_dir"] = "data"                   # LlamaFactory's default folder
    if data["dataset_dir"]:
        relative = Path(data["dataset_dir"]).expanduser()
        found = [base / relative for base in (folder, Path.cwd()) if (base / relative).is_dir()]
        data["dataset_dir"] = str((found[0] if found else folder / relative).resolve())
    mapped = sorted(key for key in recipe if key not in unused)
    return {"args": args, "hyper": hyper, "data": data, "plan": plan, "output_dir": plan.pop("output_dir", ""),
            "mapped": mapped, "unused": unused, "notes": notes}


# --------------------------------------------------------------------------- #
# Into train_lora.py
# --------------------------------------------------------------------------- #

def explicit_flags(parser: argparse.ArgumentParser, argv: list[str]) -> set[str]:
    """The destinations the command line gave (a fresh parser: its defaults are suppressed here)."""
    for action in parser._actions:
        action.default = argparse.SUPPRESS
    given, _ = parser.parse_known_args(argv)
    return set(vars(given))


def run_folder(settings: Any, output_dir: str) -> Path:
    """output_dir as one folder name under CarlEgid's runs (a new one when that name is taken)."""
    from engine.domains.science.mlresearch.training import run_record

    name = re.sub(r"[^\w.-]+", "_", output_dir.strip()).strip("._")[:80] or "recipe"
    target = run_record.runs_root(settings) / name
    return target.with_name(f"{name}-{datetime.now():%Y%m%d_%H%M%S}") if target.exists() else target


def apply(args: argparse.Namespace, parser: argparse.ArgumentParser, argv: list[str] | None, settings: Any) -> int:
    """The recipe into args (0), or 2 with the reason printed."""
    given = explicit_flags(parser, list(sys.argv[1:] if argv is None else argv))
    path = Path(args.recipe).expanduser().resolve()
    try:
        recipe, digest = read(path)
        mapped = translate(recipe, path.parent)
        overridden = sorted(key for key in mapped["args"] if key in given)
        for key, value in mapped["args"].items():
            if key not in given:
                setattr(args, key, value)
        for key, flag in (("seed", "seed"), ("cutoff_len", "max_seq")):
            if flag in given:                          # the split's seed and the cut follow the flags given too
                mapped["data"][key] = getattr(args, flag)
        hyper = dict(mapped["hyper"])
        if "hyper" in given and args.hyper:
            explicit = json.loads(args.hyper)
            if not isinstance(explicit, dict):
                raise ValueError("--hyper: a JSON object")
            overridden += sorted(f"hyper.{key}" for key in explicit if key in hyper)
            hyper.update(explicit)                     # the command line's values win, key by key
        args.hyper = json.dumps(hyper) if hyper else args.hyper
        facts: dict[str, Any] = {"recipe": {"path": str(path), "sha256": digest}}
        if mapped["data"]["datasets"] and "data" not in given:
            import lora_recipe_data

            folder, data_facts = lora_recipe_data.prepare(mapped["data"], settings, path.stem)
            args.data = str(folder)
            facts.update(data_facts)
        elif mapped["data"]["datasets"]:
            facts["data"] = f"--data {args.data} given: the recipe's dataset {', '.join(mapped['data']['datasets'])} "\
                            "not used"
        if mapped["output_dir"] and "out" not in given:
            args.out = str(run_folder(settings, mapped["output_dir"]))
    except ValueError as exc:                          # JSONDecodeError and the importer's errors included
        print(f"Recipe {path}: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"Recipe {path}: {exc}", file=sys.stderr)
        return 2
    facts.update(mapped={key: recipe[key] for key in mapped["mapped"]}, not_used=mapped["unused"],
                 command_line_wins=sorted(overridden), hyper=hyper)
    args.recipe_facts = {**facts, "_plan": mapped["plan"], "_notes": mapped["notes"], "_given": sorted(given)}
    excluded = (facts.get("held_out") or {}).get("excluded", 0)
    print(f"Recipe: {path} (sha256 {digest[:16]}): {len(mapped['mapped'])} keys mapped, {len(mapped['unused'])} not "
          f"used{f'; data {args.data}, {excluded} held-out rows excluded' if facts.get('split') else ''}")
    return 0


def adjust(plan: Any, args: argparse.Namespace, data: Any) -> Any:
    """The recipe's batch, precision and max_steps into the plan, and its notes (the plan as it is without one)."""
    facts = getattr(args, "recipe_facts", None)
    if not facts:
        return plan
    wanted, given, notes = facts["_plan"], set(facts["_given"]), list(facts["_notes"])
    hyper = facts.get("hyper") or {}
    if plan.ok and wanted.get("batch_size"):
        asked, product = wanted["batch_size"], plan.batch_size * plan.grad_accum
        if asked <= plan.batch_size:
            plan.batch_size = asked
            if "gradient_accumulation" not in hyper:   # the plan's examples per step kept
                plan.grad_accum = max(1, math.ceil(product / asked))
        else:
            if "gradient_accumulation" in hyper:
                plan.grad_accum = max(1, math.ceil(asked * int(hyper["gradient_accumulation"]) / plan.batch_size))
            notes.append(f"per_device_train_batch_size {asked} does not fit here: batch {plan.batch_size} x "
                         f"{plan.grad_accum} accumulation")
    if plan.ok and wanted.get("dtype") and plan.dtype in ("bf16", "fp16") and wanted["dtype"] != plan.dtype:
        if wanted["dtype"] == "fp16":
            plan.dtype = "fp16"
        else:
            notes.append("bf16 asked: this GPU has no bf16, fp16 kept")
    elif plan.ok and wanted.get("dtype") and plan.dtype not in ("bf16", "fp16"):
        notes.append(f"{wanted['dtype']} asked: the plan trains in {plan.dtype} on {plan.device}")
    if plan.ok and wanted.get("max_steps") and "epochs" not in given and data.train:
        per_step = plan.batch_size * plan.grad_accum * max(1, int(getattr(plan, "world_size", 1) or 1))
        plan.epochs = max(1, math.ceil(wanted["max_steps"] * per_step / data.train))
        notes.append(f"max_steps {wanted['max_steps']}: {plan.epochs} whole epochs of {data.train} examples "
                     f"({per_step} per step)")
    if facts["not_used"]:
        notes.append("not used: " + "; ".join(f"{key} ({why})" for key, why in facts["not_used"].items()))
    if facts["command_line_wins"]:
        notes.append(f"the command line wins over the recipe for {', '.join(facts['command_line_wins'])}")
    plan.notes = [*plan.notes, *(f"recipe: {note}" for note in notes)]
    return plan


def job_fields(args: argparse.Namespace, plan: Any) -> dict:
    """{"recipe": the run manifest's part} ({} without a recipe)."""
    facts = getattr(args, "recipe_facts", None)
    if not facts:
        return {}
    record = {key: value for key, value in facts.items() if not key.startswith("_")}
    transforms = [dict(step) for step in record.get("transforms") or []]
    for step in transforms:
        if step.get("step") == "truncation":
            step["seq_len"] = plan.seq_len             # where the examples are cut in this run
    record["transforms"] = transforms
    record["applied"] = {"rank": plan.lora_rank, "lora_alpha": plan.lora_alpha, "epochs": plan.epochs,
                         "batch_size": plan.batch_size, "grad_accum": plan.grad_accum, "dtype": plan.dtype,
                         "learning_rate": plan.learning_rate, "seq_len": plan.seq_len, "method": plan.method}
    return {"recipe": record}


__all__ = ["adjust", "apply", "explicit_flags", "job_fields", "read", "run_folder", "translate"]
