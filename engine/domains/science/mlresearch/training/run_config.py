"""
UNS-4: a fine-tuning run's configuration as YAML: the run's arguments (base model, data, rank, epochs, max_seq, seed,
name, the UNS-10 training logs log_to, the UNS-28 kind and a voice run's consent / name / language) and its
hyperparameters (hyperparams.py). Loading applies the same checks as the tools' arguments; saving writes a NEW file
(an existing one is replaced only with overwrite=True, the owner's explicit consent); every run folder records the
exact configuration it trained with (run_config.yaml, written by scripts/training/train_lora.py).

  parse(text) / load_file(path)  -> the flat arguments of finetune_read plan / finetune_run start
  dump(args)                     -> the YAML text of flat arguments
  save(folder, name, args)       -> the new file (FileExistsError when it exists and overwrite is False)
  record(run_dir, args)          -> <run>/run_config.yaml
  listing(folder)                -> the saved configurations, newest first
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.domains.science.mlresearch.training import hyperparams, run_logging

FORMAT = "carlegid.finetune.v1"
RECORD = "run_config.yaml"
CONFIGS = "configs"                               # <training_root>/configs/<name>.yaml
MAX_BYTES = 64 * 1024
NAME = re.compile(r"^[\w][\w.-]{0,63}$")
RUN_KEYS = {"base_model": str, "data": str, "rank": int, "epochs": int, "max_seq": int, "seed": int, "name": str,
            "log_to": str,                         # UNS-10: none | tensorboard | wandb_offline | both
            "kind": str, "consent": str, "voice_name": str, "voice_language": str,     # UNS-28 (training/kinds)
            "devices": str, "strategy": str}       # PC-5.2: the Devices choice (engine/llm/training/devices.py)
CHOICES = {"kind": ("lora", "embedding", "voice", "vision"), "consent": ("own", "given"),
           "devices": ("this_gpu", "all_gpus", "machines"), "strategy": ("ddp", "fsdp")}
SECTION = "hyperparameters"


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def validate(mapping: object) -> dict:
    """A configuration mapping -> flat, checked arguments; ValueError naming every refused key."""
    if not isinstance(mapping, dict):
        raise ValueError("a fine-tuning configuration is a YAML mapping")
    problems, args = [], {}
    for key, value in mapping.items():
        if key in ("format", SECTION) or value is None:
            continue
        kind = RUN_KEYS.get(key)
        if kind is None:
            problems.append(f"{key}: unknown (known: {', '.join([*RUN_KEYS, SECTION])})")
        elif kind is int and (isinstance(value, bool) or not isinstance(value, int)):
            problems.append(f"{key}: a whole number")
        elif kind is str and not (isinstance(value, str) and value.strip()):
            problems.append(f"{key}: a text")
        elif key == "log_to" and value not in run_logging.TARGETS:
            problems.append(f"log_to: one of {', '.join(run_logging.TARGETS)}")
        elif key in CHOICES and value not in CHOICES[key]:
            problems.append(f"{key}: one of {', '.join(CHOICES[key])}")
        else:
            args[key] = value.strip() if isinstance(value, str) else value
    if mapping.get("format") not in (None, FORMAT):
        problems.append(f"format: {mapping.get('format')!r} is not {FORMAT}")
    try:
        args.update(hyperparams.validate(mapping.get(SECTION)))
    except ValueError as exc:
        problems.append(str(exc))
    if problems:
        raise ValueError("configuration refused: " + "; ".join(problems))
    return args


def parse(text: str) -> dict:
    import yaml

    if len(text.encode("utf-8")) > MAX_BYTES:
        raise ValueError(f"configuration refused: larger than {MAX_BYTES // 1024} KB")
    try:
        mapping = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ValueError(f"configuration refused: not valid YAML ({str(exc).splitlines()[0]})") from None
    return validate(mapping)


def load_file(path: Path) -> dict:
    path = Path(path).expanduser()
    if not path.is_file():
        raise ValueError(f"configuration {path}: file not found")
    return parse(path.read_text(encoding="utf-8"))


def merged(args: dict) -> dict:
    """A call's arguments over the YAML file its `config` names (explicit arguments win)."""
    if not args.get("config"):
        return args
    explicit = {key: value for key, value in args.items() if key != "config" and value is not None}
    return {**load_file(Path(str(args["config"]))), **explicit}


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #

def dump(args: dict) -> str:
    import yaml

    run = {key: args[key] for key in RUN_KEYS if args.get(key) is not None}
    hyper = {key: args[key] for key in hyperparams.FIELDS if args.get(key) is not None}
    document = {"format": FORMAT, **run, **({SECTION: hyper} if hyper else {})}
    return ("# CarlEgid fine-tuning configuration (finetune_read plan / finetune_run start / the Training page)\n"
            + yaml.safe_dump(document, sort_keys=False, allow_unicode=True))


def config_path(folder: Path, name: str) -> Path:
    stem = str(name or "").strip().removesuffix(".yaml")
    if not NAME.match(stem):
        raise ValueError("configuration name: letters, digits, '.', '-' or '_' (at most 64)")
    return Path(folder) / f"{stem}.yaml"


def save(folder: Path, name: str, args: dict, overwrite: bool = False) -> Path:
    """Writes the configuration as <folder>/<name>.yaml; an existing file only with overwrite (the owner's OK)."""
    text = dump(validate_flat(args))
    path = config_path(folder, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not overwrite:
        raise FileExistsError(f"{path.name} exists: confirm to replace it")
    tmp = path.with_suffix(".yaml.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return path


def validate_flat(args: dict) -> dict:
    """Flat arguments (a form, a call) through the same checks as a file."""
    run = {key: args[key] for key in RUN_KEYS if args.get(key) is not None}
    hyper = {key: args[key] for key in hyperparams.FIELDS if args.get(key) is not None}
    return validate({**run, SECTION: hyper})


def record(run_dir: Path, args: dict) -> Path:
    """<run>/run_config.yaml: the configuration the run trains with (its folder is new: never replaced)."""
    path = Path(run_dir) / RECORD
    path.write_text(dump(args), encoding="utf-8")
    return path


def listing(folder: Path) -> list[dict]:
    folder = Path(folder)
    if not folder.is_dir():
        return []
    found = [(path.stat().st_mtime, path) for path in folder.glob("*.yaml") if path.is_file()]
    return [{"name": path.stem, "path": str(path), "modified": mtime} for mtime, path in sorted(found, reverse=True)]
