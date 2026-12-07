"""
The dataset side of the trajectory export (export_trajectories.py, decision D110): leakage between the sets, the
dataset card and version, the owner's consent record and the sample shown to the owner.

  drop_leaks(reference, candidates)   the candidates that are exact or near duplicates of a reference example are
                                      removed (mlresearch datasets.leakage: MinHash + exact Jaccard; a chat split is
                                      necessary, not sufficient); used for train / validation and frozen set / export
  dataset_version(out_dir)            sha256 of train.jsonl + validation.jsonl: it changes exactly when the data does
  write_card(...)                     DATASET_CARD.md: sources, filters, counts, licence, sha256 of every file
  record_consent(out_dir, record)     the owner's OK of this export, appended to consents.jsonl (never rewritten)
  sample_text(examples, count, seed)  a few examples, readable, for the owner to check before the first training
  confirm_sample(out_dir)             the owner read sample.md: its sha256 recorded in sample_read.json
  sample_unread(out_dir)              "" when the export's sample was read, else why training must wait (I213 F1)
"""

from __future__ import annotations

import hashlib
import json
import os
import random
from pathlib import Path

from engine.domains.science.mlresearch.datasets import card, leakage

NEAR_THRESHOLD = 0.8                      # Jaccard of character 5-shingles from which two examples are one
TRAIN, VALIDATION = "train.jsonl", "validation.jsonl"
CARD, CONSENTS, SAMPLE = "DATASET_CARD.md", "consents.jsonl", "sample.md"
SAMPLE_READ = "sample_read.json"         # the owner's confirmation that sample.md was read (train_lora.py --sample-read)
SAMPLE_CHARS = 1500                       # a message of the sample is cut beyond this
LICENCE = {"licence": "The owner's own data", "class": "private: not redistributable",
           "source": "the owner's CarlEgid conversations",
           "summary": "Exported with the owner's explicit OK (--opt-in), recorded in consents.jsonl."}


def comparison_text(example: dict) -> str:
    """What two examples are compared on: every message but the system prompt, with the tool call arguments."""
    parts = []
    for message in example["messages"]:
        if message["role"] == "system":
            continue
        parts.append(message.get("content") or "")
        parts += [json.dumps(call["function"], sort_keys=True, ensure_ascii=False)
                  for call in message.get("tool_calls") or []]
    return "\n".join(parts)


# --------------------------------------------------------------------------- #
# Leakage
# --------------------------------------------------------------------------- #

def drop_leaks(reference: list[dict], candidates: list[dict], threshold: float = NEAR_THRESHOLD
               ) -> tuple[list[dict], dict[str, int]]:
    """(candidates kept, {"exact": n, "near": n} removed): checked again until no candidate leaks."""
    kept, removed = list(candidates), {"exact": 0, "near": 0}
    base = [{"text": comparison_text(e)} for e in reference]
    while kept and base:
        report = leakage({"reference": base, "candidate": [{"text": comparison_text(e)} for e in kept]},
                         fields=["text"], threshold=threshold)
        across = report["across"]["reference / candidate"]           # at most MAX_EXAMPLES pairs per round
        exact = {pair["candidate"] for pair in across["examples"]}
        near = {pair["candidate"] for pair in across.get("near_examples", [])} - exact
        if not exact and not near:
            break
        removed["exact"] += len(exact)
        removed["near"] += len(near)
        kept = [e for index, e in enumerate(kept) if index not in exact | near]
    return kept, removed

# --------------------------------------------------------------------------- #
# Files, version, card
# --------------------------------------------------------------------------- #

def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def dataset_version(out_dir: Path) -> str:
    """sha256 over the train and validation files (name + content of each, in that order; an absent one: empty)."""
    digest = hashlib.sha256()
    for name in (TRAIN, VALIDATION):
        path = Path(out_dir) / name
        digest.update(name.encode() + b"\0" + (path.read_bytes() if path.is_file() else b"") + b"\0")
    return digest.hexdigest()


def owner_only(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def write_card(out_dir: Path, train: list[dict], validation: list[dict], manifest: dict) -> Path:
    """The dataset card (mlresearch datasets.card) plus the export's sources, filters, counts and file hashes."""
    files = {"train": [out_dir / TRAIN], "validation": [out_dir / VALIDATION]}
    leak = leakage({"train": [{"text": comparison_text(e)} for e in train],
                    "validation": [{"text": comparison_text(e)} for e in validation]},
                   fields=["text"], threshold=NEAR_THRESHOLD) if train and validation else None
    text = card("CarlEgid coding trajectories", {"train": train, "validation": validation}, files, leak,
                licence=LICENCE)
    counts = {key: manifest[key] for key in ("train", "validation", "excluded", "duplicates", "secrets_masked",
                                             "pii_masked", "leaks_removed")}
    frozen = manifest.get("frozen_evaluation") or {}
    lines = ["", "## Sources", "",
             f"- the conversation database {manifest['database']} (read-only): the owner's coding turns",
             "- restore points undone (data/checkpoints/<chat>/reverts.json)", "", "## Filters", "",
             *[f"- {line}" for line in manifest["filters"]], "", "## Counts", "",
             "```json", json.dumps(counts, indent=1, sort_keys=True), "```", "",
             "## Frozen evaluation set", "",
             f"{frozen.get('status', 'none')}: {frozen.get('chats', 0)} held-out chats, {frozen.get('examples', 0)} "
             f"examples, {len(frozen.get('bench', []))} coding-bench tasks referenced; never in train / validation.",
             "", "## Files (sha256)", "", "| file | sha256 |", "|---|---|",
             *[f"| {name} | {digest} |" for name, digest in sorted(manifest["files"].items())], "",
             f"Dataset version: `{manifest['dataset_version']}` (sha256 of {TRAIN} + {VALIDATION}).", ""]
    path = out_dir / CARD
    path.write_text(text + "\n".join(lines), encoding="utf-8")
    owner_only(path)
    return path


# --------------------------------------------------------------------------- #
# Consent and sample
# --------------------------------------------------------------------------- #

def record_consent(out_dir: Path, record: dict) -> None:
    """Appends the owner's OK of one export (date, what, counts) to consents.jsonl."""
    path = out_dir / CONSENTS
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    owner_only(path)


def first_export(out_dir: Path) -> bool:
    return not (out_dir / CONSENTS).is_file()


def sample_text(examples: list[dict], count: int, seed: int = 0) -> str:
    """Markdown of `count` examples picked with the seed, as they will be trained on (already redacted)."""
    chosen = random.Random(seed).sample(examples, min(count, len(examples)))
    lines = [f"# Sample of the export ({len(chosen)} of {len(examples)} examples)", "",
             "Read it before the first training: everything here is what the model would learn from.", ""]
    for example in chosen:
        lines += [f"## Example {example['id']}", ""]
        for message in example["messages"]:
            if message["role"] == "system":
                continue
            body = (message.get("content") or "")[:SAMPLE_CHARS]
            calls = [f"{call['function']['name']}({json.dumps(call['function']['arguments'], ensure_ascii=False)})"
                     for call in message.get("tool_calls") or []]
            lines.append(f"**{message['role']}**{' ' + message['name'] if message.get('name') else ''}: "
                         + "; ".join(filter(None, [body, *calls])))
            lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# The sample read before training (I213 F1)
# --------------------------------------------------------------------------- #

def confirm_sample(out_dir: Path) -> str:
    """Records that the owner read this folder's sample.md; returns its sha256 (ValueError when there is none)."""
    sample = Path(out_dir) / SAMPLE
    if not sample.is_file():
        raise ValueError(f"{sample}: no sample to confirm (export_trajectories.py writes it, --sample N)")
    digest = file_sha256(sample)
    from datetime import datetime, timezone
    record = {"sample_sha256": digest, "dataset_version": dataset_version(Path(out_dir)),
              "confirmed": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    (Path(out_dir) / SAMPLE_READ).write_text(json.dumps(record, indent=1), encoding="utf-8")
    return digest


def sample_unread(out_dir: Path) -> str:
    """
    "" when training may start: the sample of this export was read (its sha256 confirmed), or this export wrote no
    sample and one of an earlier export into the folder was. Otherwise the reason, with the command to confirm.
    """
    folder = Path(out_dir)
    how = f"read {folder / SAMPLE}, then confirm: python scripts/training/train_lora.py --data {folder} --sample-read"
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return f"{folder}: no manifest.json, not an export of export_trajectories.py (its consent and sample)"
    try:
        confirmed = json.loads((folder / SAMPLE_READ).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return f"the export's sample was never confirmed as read: {how}"
    current = (manifest.get("files") or {}).get(SAMPLE)
    if current and confirmed.get("sample_sha256") != current:
        return f"this export wrote a new sample, not the one confirmed: {how}"
    return ""
