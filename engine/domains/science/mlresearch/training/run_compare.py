"""
CA-7 (B16): fine-tuning runs side by side, and "repeat with one change". Every value is one the run already recorded
(its own files, read only): nothing is measured, estimated or filled in here.

  data_hash         reproducibility.json dataset.version (sha256 of train.jsonl + validation.jsonl)
  seed              reproducibility.json, else the run's configuration
  hardware          reproducibility.json hardware_fingerprint (a measure compares only on the same one)
  kind              plan.json: lora, embedding, voice (UNS-28)
  params.<name>     run_config.yaml: the exact configuration the run trained with (every hyperparameter resolved);
                    a run without one: what its plan.json says (rank, epochs, learning rate, alpha, data, base model)
  plan.<name>       plan.json's own choices the configuration does not name (method, device, dtype, batch, backend...)
  status            run.json
  steps ... energy_wh   metrics/run_metrics.json (RunMeter in the worker, EnergyMeter in the supervisor)
  eval.<name>       metrics/eval.json: the held-out (validation) loss and quality at the end of the run;
                    eval.precision says whether it was measured in bf16 or NF4 (INF-9)
  retrieval.<name>  metrics/retrieval.json "after": an embedding run's held-out retrieval

  compare(run_dirs)          {"runs": [{"handle", "fields"}], "fields": [{"name", "group"}], "differing": [names],
                             "repeatable": [names]}; a field a run did not record is None for it
  clone_with_change(...)     a NEW saved configuration (<training_root>/configs/<name>.yaml): the run's
                             run_config.yaml byte for byte except the one field; ValueError for an unknown field, a
                             value the configuration checks refuse, or no change; never replaces a file

Standard library and the configuration modules only (no torch).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from engine.domains.science.mlresearch.training import hyperparams, run_config
from engine.domains.science.mlresearch.training import run_files as files

MAX_RUNS = 8
PARAMS, PLAN = "params.", "plan."
PLAN_KEYS = ("method", "device", "dtype", "seq_len", "batch_size", "backend", "chunked_loss", "packing", "recompute",
             "full_layers", "offload_layers", "liger", "kernels", "base_dtype", "techniques")   # PC-5.1: own techniques
# (field, run_metrics.json key)
MEASURES = (("steps", "steps"), ("tokens_trained", "tokens_trained"), ("tokens_per_s", "tokens_per_s"),
            ("peak_vram_mb", "peak_vram_allocated_mb"), ("peak_device_used_mb", "peak_device_used_mb"),
            ("peak_rss_mb", "peak_rss_mb"), ("train_wall_s", "train_wall_s"), ("run_wall_s", "run_wall_s"),
            ("energy_wh", "energy_wh"))
EVAL_SKIPPED = ("eval_runtime", "eval_samples_per_second", "eval_steps_per_second", "epoch")
GROUPS = ("inputs", "params", "plan", "measures", "quality")
NAME_CHARACTERS = re.compile(r"[^\w.-]+")


# --------------------------------------------------------------------------- #
# One run's fields
# --------------------------------------------------------------------------- #

def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def configuration(run_dir: Path, job: dict | None = None) -> dict:
    """The run's flat configuration: run_config.yaml, else what its plan.json says."""
    path = Path(run_dir) / run_config.RECORD
    if path.is_file():
        try:
            return run_config.load_file(path)
        except ValueError:
            pass                                       # a damaged record: the plan's values below
    job = files.read_json(Path(run_dir) / files.PLAN) if job is None else job
    plan = job.get("plan") or {}
    known = {"base_model": job.get("base_model"), "data": job.get("data_dir"), "rank": plan.get("lora_rank"),
             "epochs": plan.get("epochs"), "seed": plan.get("seed"), "learning_rate": plan.get("learning_rate"),
             "lora_alpha": plan.get("lora_alpha")}
    return {key: value for key, value in known.items() if value is not None}


def fields_of(run_dir: Path) -> dict[str, tuple[str, Any]]:
    """{field: (group, value)} of one run, from its files only."""
    run_dir = Path(run_dir)
    job = files.read_json(run_dir / files.PLAN)
    plan = job.get("plan") or {}
    record = files.read_json(run_dir / files.REPRODUCIBILITY)
    config = configuration(run_dir, job)
    seed = record.get("seed", config.get("seed", plan.get("seed")))
    found: dict[str, tuple[str, Any]] = {
        "data_hash": ("inputs", (record.get("dataset") or {}).get("version")),
        "seed": ("inputs", seed),
        "hardware": ("inputs", record.get("hardware_fingerprint")),
        "kind": ("inputs", job.get("kind") or "lora"),
    }
    for key, value in config.items():
        if key != "seed":                              # the seed is an input of its own
            found[PARAMS + key] = ("params", value)
    for key in PLAN_KEYS:
        if key in plan:
            found[PLAN + key] = ("plan", plan[key])
    found["status"] = ("measures", files.read_json(run_dir / files.RUN).get("status"))
    measures = files.read_json(run_dir / files.METRICS / files.RUN_METRICS)
    for name, key in MEASURES:
        found[name] = ("measures", measures.get(key))
    evaluated = files.read_json(run_dir / files.METRICS / "eval.json")
    for key, value in evaluated.items():
        if key not in EVAL_SKIPPED and _number(value):
            found[f"eval.{key.removeprefix('eval_')}"] = ("quality", value)
    if isinstance(evaluated.get("eval_precision"), str):     # INF-9: bf16 / nf4, a loss compares only within one
        found["eval.precision"] = ("quality", evaluated["eval_precision"])
    after = files.read_json(run_dir / files.METRICS / "retrieval.json").get("after") or {}
    for key, value in (after.items() if isinstance(after, dict) else ()):
        if key != "queries" and _number(value):
            found[f"retrieval.{key}"] = ("quality", value)
    return found


# --------------------------------------------------------------------------- #
# Side by side
# --------------------------------------------------------------------------- #

def _same(values: list[Any]) -> bool:
    texts = {json.dumps(value, sort_keys=True, default=str) for value in values}
    return len(texts) <= 1


def compare(run_dirs: list[Path]) -> dict:
    """The runs' fields side by side, in group order, and the fields whose values differ between them."""
    if not run_dirs:
        raise ValueError("choose at least one run to compare")
    if len(run_dirs) > MAX_RUNS:
        raise ValueError(f"at most {MAX_RUNS} runs at a time")
    each = [(Path(run_dir).name, fields_of(Path(run_dir))) for run_dir in run_dirs]
    order: dict[str, list[str]] = {group: [] for group in GROUPS}
    for _, found in each:
        for name, (group, _) in found.items():
            if name not in order[group]:
                order[group].append(name)
    names = [name for group in GROUPS for name in order[group]]
    groups = {name: group for group in GROUPS for name in order[group]}
    rows = [{"handle": handle, "fields": {name: found[name][1] if name in found else None for name in names}}
            for handle, found in each]
    differing = [name for name in names if not _same([row["fields"][name] for row in rows])]
    return {"runs": rows, "fields": [{"name": name, "group": groups[name]} for name in names],
            "differing": differing, "repeatable": [name for name in names if repeatable(name)]}


# --------------------------------------------------------------------------- #
# Repeat with one change
# --------------------------------------------------------------------------- #

def setting(field: str) -> str:
    """The configuration key a comparison field (or a plain key) names; ValueError when it is not a run setting."""
    name = str(field or "").strip().removeprefix(PARAMS)
    if name in run_config.RUN_KEYS or name in hyperparams.FIELDS:
        return name
    known = ", ".join([*run_config.RUN_KEYS, *hyperparams.FIELDS])
    raise ValueError(f"{field}: not a setting of a run, so it cannot be changed (settings: {known})")


def repeatable(field: str) -> bool:
    try:
        setting(field)
    except ValueError:
        return False
    return True


def _coerced(name: str, value: Any) -> Any:
    """A value typed in a form (a text) as the setting's own type; the configuration checks do the rest."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    if run_config.RUN_KEYS.get(name) is int:
        try:
            return int(text)
        except ValueError:
            raise ValueError(f"{name}: a whole number") from None
    field = hyperparams.FIELDS.get(name)
    if field is not None and field.kind == "boolean":
        lowered = text.lower()
        if lowered in ("true", "yes", "on", "1"):
            return True
        if lowered in ("false", "no", "off", "0"):
            return False
        raise ValueError(f"{name}: true or false")
    return text


def _entry(name: str, value: Any, nested: bool) -> list[str]:
    """The YAML lines of one key as run_config.dump writes it (two spaces in under hyperparameters)."""
    import yaml

    block = yaml.safe_dump({name: value}, sort_keys=False, allow_unicode=True)
    return [("  " + line) if nested else line for line in block.splitlines(keepends=True)]


def _continues(line: str, indent: str) -> bool:
    """A line that belongs to the key above it: deeper, or a list item of a block list."""
    return line.startswith(indent + " ") or line.startswith(indent + "- ")


def spliced(text: str, name: str, value: Any) -> str:
    """The configuration text with only `name`'s lines replaced (added when it was absent): every other byte kept."""
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    nested = name in hyperparams.FIELDS
    indent = "  " if nested else ""
    section = next((index for index, line in enumerate(lines) if re.match(rf"^{run_config.SECTION}:\s*$", line)), None)
    first, last = 0, len(lines)
    if nested and section is not None:
        first = section + 1
        last = next((index for index in range(first, len(lines)) if lines[index].strip()
                     and not lines[index].startswith(" ") and not lines[index].startswith("#")), len(lines))
    key = re.compile(rf"^{indent}{re.escape(name)}:(\s|$)")
    found = next((index for index in range(first, last) if key.match(lines[index])), None) \
        if (not nested or section is not None) else None
    entry = _entry(name, value, nested)
    if found is not None:
        end = found + 1
        while end < len(lines) and _continues(lines[end], indent):
            end += 1
        lines[found:end] = entry
    elif nested and section is None:
        lines += [f"{run_config.SECTION}:\n", *entry]
    elif nested:
        lines[last:last] = entry
    else:
        at = section if section is not None else len(lines)
        lines[at:at] = entry
    return "".join(lines)


def _new_name(folder: Path, wanted: str, base: str) -> Path:
    if wanted:
        return run_config.config_path(folder, wanted)
    stem = NAME_CHARACTERS.sub("-", base).strip("-.")[:56] or "repeat"
    for number in range(1, 1000):
        path = run_config.config_path(folder, stem if number == 1 else f"{stem}-{number}")
        if not path.exists():
            return path
    raise ValueError("too many configurations with this name: give one")


def clone_with_change(run_dir: Path, field: str, value: Any, folder: Path, name: str = "") -> dict:
    """
    Writes a new configuration identical to the run's run_config.yaml except `field` = `value` (checked like any
    configuration). Without `name` it is "<run>-<setting>" (a number added while one exists); a given name that exists
    is a FileExistsError: a clone never replaces a file.
    """
    run_dir = Path(run_dir)
    key = setting(field)
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError(f"{key}: give its new value")      # a setting is changed, never removed, by a repeat
    source = run_dir / run_config.RECORD
    if not source.is_file():
        raise ValueError(f"{run_dir.name} has no {run_config.RECORD}: it cannot be repeated with one change")
    text = source.read_text(encoding="utf-8")
    args = run_config.parse(text)
    changed = run_config.validate_flat({**args, key: _coerced(key, value)})
    if _same([args.get(key), changed.get(key)]):
        raise ValueError(f"{key} is already {args.get(key)!r} in {run_dir.name}: nothing would change")
    clone = spliced(text, key, changed[key])
    try:
        same = run_config.parse(clone) == changed
    except ValueError:
        same = False
    if not same:                                        # a layout the splice does not know: the plain dump
        clone = run_config.dump(changed)
    path = _new_name(Path(folder), name, f"{run_dir.name}-{key}")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as handle:
            handle.write(clone)
    except FileExistsError:
        raise FileExistsError(f"{path.name} exists: give another name") from None
    return {"name": path.stem, "path": str(path), "source": run_dir.name, "field": key, "before": args.get(key),
            "value": changed[key], "args": changed}
