"""
The data side of the OpenAI-compatible fine-tuning API (proposal item 07): an uploaded training file checked line by
line, the job's request mapped onto CarlEgid's run arguments, and the training folder made BY THE DATASET IMPORTER
(dataset_import.import_dataset: the exact duplicates and near duplicates counted, the token lengths measured with the
base model's own tokenizer, sample.md, DATASET_CARD.md and manifest.json written), so an API job trains on exactly
what a Training page import would.

  check_lines(path)          the chat-format check of an upload (OpenAI's format: {"messages": [...]}, "tools"):
                             (examples, errors with their line numbers, stats); every conversation goes through the
                             importer's own check_messages, so a file accepted here is a file the import keeps whole
  run_arguments(body, ...)   the job's hyperparameters -> finetune_run start arguments (ValueError naming the field)
  prepare(...)               the dataset folder of a job, its sample confirmed by the owner's API request

The upload never trains on anything it did not show: "weight": 0 turns, images (vision: on hold) and preference
pairs (DPO: on hold) are refused with their line, never dropped in silence.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

ROLES = {"system", "developer", "user", "assistant", "tool"}
MAX_ERRORS = 10
BASE_LEARNING_RATE = 2e-4            # the plan's peak learning rate without an override (hyperparams.FIELDS)
MAX_EPOCHS = 50
MAX_ACCUMULATION = 256
CHARS_PER_TOKEN = 3.5                # the planner's estimate (train_lora.py)
SAMPLE_READ = "sample_read.json"     # scripts/training/trajectory_dataset.py: the gate I213 F1 reads


# --------------------------------------------------------------------------- #
# The upload's check
# --------------------------------------------------------------------------- #

def _text(content: Any) -> str | None:
    """A message's content as text: a string, or the text parts of a list; None when it holds something else."""
    if content is None or isinstance(content, str):
        return content or ""
    if isinstance(content, list):
        parts = []
        for part in content:
            if not isinstance(part, dict) or part.get("type") != "text" or not isinstance(part.get("text"), str):
                return None
            parts.append(part["text"])
        return "".join(parts)
    return None


def normalised(row: dict) -> tuple[dict | None, str]:
    """(the example as the importer reads it, "") or (None, the reason): developer -> system, text parts -> text."""
    if "messages" not in row:
        if "preferred_output" in row or "non_preferred_output" in row:
            return None, "preference pairs (DPO) are on hold in CarlEgid: only supervised examples are trained"
        return None, 'no "messages" list (the chat format: {"messages": [{"role", "content"}, ...]})'
    messages = row["messages"]
    if not isinstance(messages, list) or not messages:
        return None, '"messages" must be a non-empty list'
    out = []
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            return None, f"message {index}: not an object"
        role = message.get("role")
        if role not in ROLES:
            return None, f"message {index}: role must be one of {', '.join(sorted(ROLES))}"
        if message.get("weight") not in (None, 1):
            return None, f"message {index}: weight 0 is not supported (each assistant turn is trained)"
        text = _text(message.get("content"))
        if text is None:
            return None, f"message {index}: content must be text (images: vision fine-tuning is on hold)"
        item = {"role": "system" if role == "developer" else role, "content": text}
        for key in ("tool_calls", "name", "tool_call_id"):
            if message.get(key) is not None:
                item[key] = message[key]
        out.append(item)
    from engine.domains.science.mlresearch.dataset_import.formats import check_messages

    reason, _empty = check_messages(out)
    if reason:
        return None, reason
    example: dict = {"messages": out}
    if isinstance(row.get("tools"), list):
        example["tools"] = row["tools"]
    elif isinstance(row.get("functions"), list):
        example["tools"] = [{"type": "function", "function": item} for item in row["functions"]]
    return example, ""


def check_lines(path: Path) -> tuple[int, list[str], dict]:
    """(examples, the first errors as "line N: why", {"lines", "tokens_estimate", "assistant_turns"})."""
    examples, errors, characters, turns, lines = 0, [], 0, 0, 0
    with Path(path).open("rb") as handle:
        for number, raw in enumerate(handle, 1):
            if not raw.strip():
                continue
            lines += 1
            try:
                row = json.loads(raw)
            except ValueError:
                reason = "not valid JSON"
            else:
                example, reason = normalised(row) if isinstance(row, dict) else (None, "not a JSON object")
                if example is not None:
                    examples += 1
                    characters += sum(len(m.get("content") or "") for m in example["messages"])
                    turns += sum(m["role"] == "assistant" for m in example["messages"])
            if reason and len(errors) < MAX_ERRORS:
                errors.append(f"line {number}: {reason}")
            elif reason:
                errors.append("...")
                break
    return examples, errors, {"lines": lines, "tokens_estimate": round(characters / CHARS_PER_TOKEN),
                              "assistant_turns": turns}


# --------------------------------------------------------------------------- #
# The request -> the run's arguments
# --------------------------------------------------------------------------- #

def _hyper(body: dict) -> dict:
    """The hyperparameters of the request: method.supervised.hyperparameters, else the legacy top-level ones."""
    method = body.get("method") or {}
    if not isinstance(method, dict):
        raise ValueError("method: an object")
    kind = method.get("type") or "supervised"
    if kind != "supervised":
        raise ValueError(f"method.type {kind!r}: only supervised fine-tuning runs here (DPO and reinforcement "
                         "fine-tuning are on hold)")
    nested = (method.get("supervised") or {}).get("hyperparameters") if isinstance(method.get("supervised"), dict) else None
    chosen = nested if nested is not None else body.get("hyperparameters") or {}
    if not isinstance(chosen, dict):
        raise ValueError("hyperparameters: an object")
    return chosen


def _auto_or(value: Any, name: str, kind: type, low: float, high: float):
    if value in (None, "auto"):
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or (kind is int and not float(value).is_integer()):
        raise ValueError(f"{name}: \"auto\" or a {'whole ' if kind is int else ''}number")
    if not low <= value <= high:
        raise ValueError(f"{name}: between {low:g} and {high:g}")
    return kind(value)


def run_arguments(body: dict, base_model: str, data: str, name: str) -> tuple[dict, dict]:
    """(finetune_run start arguments, the hyperparameters as the job reports them before the plan)."""
    hyper = _hyper(body)
    unknown = sorted(set(hyper) - {"n_epochs", "batch_size", "learning_rate_multiplier"})
    if unknown:
        raise ValueError(f"hyperparameters: unknown {', '.join(unknown)} (n_epochs, batch_size, "
                         "learning_rate_multiplier; CarlEgid's own in the \"carlegid\" object)")
    epochs = _auto_or(hyper.get("n_epochs"), "n_epochs", int, 1, MAX_EPOCHS)
    batch = _auto_or(hyper.get("batch_size"), "batch_size", int, 1, MAX_ACCUMULATION)
    multiplier = _auto_or(hyper.get("learning_rate_multiplier"), "learning_rate_multiplier", float, 1e-3, 50.0)
    args: dict = {"base_model": base_model, "data": data, "name": name}
    if epochs:
        args["epochs"] = epochs
    if batch:
        args["gradient_accumulation"] = batch          # with the plan's micro-batch: reported once planned
    if multiplier:
        args["learning_rate"] = BASE_LEARNING_RATE * multiplier
    seed = body.get("seed")
    if seed is not None:
        if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= 2**31 - 1:
            raise ValueError("seed: a whole number between 0 and 2147483647")
        args["seed"] = seed
    extra = body.get("carlegid") or {}
    if not isinstance(extra, dict):
        raise ValueError("carlegid: an object of CarlEgid's own run arguments (rank, max_seq, lora_alpha, ...)")
    from engine.domains.science.mlresearch.training import hyperparams, run_config

    allowed = {"rank", "max_seq", "log_to", *hyperparams.FIELDS}
    refused = sorted(set(extra) - allowed - {"validation_ratio", "dedupe"})
    if refused:
        raise ValueError(f"carlegid: unknown {', '.join(refused)} (known: {', '.join(sorted(allowed))}, "
                         "validation_ratio, dedupe)")
    args.update({key: value for key, value in extra.items() if key in allowed})
    args = run_config.validate_flat(args)               # the Training page's own checks
    reported = {"n_epochs": epochs or "auto", "batch_size": batch or "auto",
                "learning_rate_multiplier": multiplier or "auto"}
    return args, reported


# --------------------------------------------------------------------------- #
# The job's dataset folder
# --------------------------------------------------------------------------- #

def _staged(blob: Path, target: Path) -> None:
    """The upload's examples as the importer reads them (normalised; the check already refused bad lines)."""
    with Path(blob).open("rb") as source, Path(target).open("w", encoding="utf-8") as out:
        for raw in source:
            if raw.strip():
                example, _ = normalised(json.loads(raw))
                if example is not None:
                    out.write(json.dumps(example, ensure_ascii=False) + "\n")


def prepare(settings: Any, job: dict, train_blob: Path, validation_blob: Path | None, base_model: str,
            options: dict) -> tuple[Path, dict]:
    """
    (the dataset folder, the import report) of the job: the upload(s) imported into a NEW folder of the training
    datasets; the sample the importer wrote is confirmed by the request (the owner's own key sent this data: the
    consent record says so, beside the dataset).
    """
    import shutil
    import tempfile

    from engine.domains.science.mlresearch.dataset_import import ImportOptions, default_root, import_dataset
    from engine.domains.science.mlresearch.training import run_files

    datasets = default_root(settings)
    datasets.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{job['id']}.upload-", dir=datasets))
    try:
        _staged(train_blob, staging / "train.jsonl")
        if validation_blob is not None:
            _staged(validation_blob, staging / "validation.jsonl")
        given = validation_blob is not None
        result = import_dataset(
            [staging / "train.jsonl", *([staging / "validation.jsonl"] if given else [])],
            ImportOptions(format="messages", validation_ratio=0.0 if given else float(options.get("validation_ratio")
                                                                                       or 0.0),
                          dedupe=str(options.get("dedupe") or "report"), tokenizer=base_model,
                          name=f"api-{job['id']}"),
            out=datasets / f"api-{job['id']}")
    finally:
        shutil.rmtree(staging, ignore_errors=True)          # only the job's own staging copies
    folder = Path(result.folder)
    sample = folder / "sample.md"
    if sample.is_file():
        import hashlib

        run_files.write_json(folder / SAMPLE_READ, {
            "sample_sha256": hashlib.sha256(sample.read_bytes()).hexdigest(),
            "confirmed": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "confirmed_by": f"the owner's API request that created {job['id']} (the uploaded data is the caller's own)"})
    run_files.append_line(folder / "consents.jsonl", {
        "at": time.time(), "source": "OpenAI-compatible fine-tuning API", "job": job["id"],
        "files": [job.get("training_file"), job.get("validation_file")], "key": job.get("key_id") or "settings key"})
    return folder, result.report
