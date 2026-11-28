"""
The files of an imported dataset, in the layout scripts/training/train_lora.py reads:

  train.jsonl / validation.jsonl   one example per line (validation.jsonl always exists, maybe empty)
  sample.md                        a few rows picked with the seed: the owner reads it before the first training
                                   (train_lora.py --sample-read, I213 F1: never trained on rows nobody looked at)
  DATASET_CARD.md                  mlresearch datasets.card() plus the import's sources, options and counts
  manifest.json                    the import key, the sha256 of the files above and the dataset version
  import_report.json               the full report (rows, drops and reasons, duplicates, token lengths, timings)
Every file is written owner-only.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
from collections.abc import Iterator
from pathlib import Path

from engine.domains.science.mlresearch import datasets
from engine.domains.science.mlresearch.dataset_import.cache import BLOCK, MANIFEST, file_sha256

TRAIN, VALIDATION = "train.jsonl", "validation.jsonl"
SPLIT_FILES = {"train": TRAIN, "validation": VALIDATION}
SAMPLE, CARD, REPORT = "sample.md", "DATASET_CARD.md", "import_report.json"
SAMPLE_CHARS = 1500


def owner_only(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# The split files, written line by line (a dry run only counts)
# --------------------------------------------------------------------------- #

class SplitFiles:
    def __init__(self, folder: Path | None) -> None:
        self.folder = folder
        self.counts = {"train": 0, "validation": 0}
        self.handles = {split: (folder / name).open("w", encoding="utf-8") for split, name in SPLIT_FILES.items()} \
            if folder else {}

    def write(self, split: str, example: dict) -> None:
        if self.handles:
            self.handles[split].write(json.dumps(example, ensure_ascii=False) + "\n")
        self.counts[split] += 1

    def close(self) -> None:
        for handle in self.handles.values():
            handle.close()

    def remove_lines(self, split: str, drop: set[int]) -> list[str]:
        """Rewrites the split without the lines at those 0-based positions; returns the removed lines."""
        self.counts[split] -= len(drop)
        if not self.folder or not drop:
            return []
        path = self.folder / SPLIT_FILES[split]
        temporary = path.with_suffix(".tmp")
        removed = []
        with path.open(encoding="utf-8") as source, temporary.open("w", encoding="utf-8") as target:
            for index, line in enumerate(source):
                if index in drop:
                    removed.append(line)
                else:
                    target.write(line)
        os.replace(temporary, path)
        return removed

    def move_line(self, position: int, source: str, target: str) -> None:
        """The line at `position` of one split appended to the other."""
        lines = self.remove_lines(source, {position})
        self.counts[target] += 1
        if self.folder:
            with (self.folder / SPLIT_FILES[target]).open("a", encoding="utf-8") as handle:
                handle.writelines(lines)


class JsonlView:
    """The rows of a written split, read again on each pass (datasets.card counts and profiles them)."""

    def __init__(self, path: Path, count: int) -> None:
        self.path, self.count = path, count

    def __len__(self) -> int:
        return self.count

    def __iter__(self) -> Iterator[dict]:
        with self.path.open(encoding="utf-8") as handle:
            for line in handle:
                yield json.loads(line)


# --------------------------------------------------------------------------- #
# Sample (reservoir: bounded memory, the same rows for the same seed)
# --------------------------------------------------------------------------- #

class Reservoir:
    def __init__(self, size: int, seed: int) -> None:
        self.size, self.seen, self.items = size, 0, []
        self.random = random.Random(seed)

    def offer(self, example: dict) -> None:
        self.seen += 1
        if len(self.items) < self.size:
            self.items.append(example)
        elif (slot := self.random.randrange(self.seen)) < self.size:
            self.items[slot] = example


def sample_text(examples: list[dict], total: int) -> str:
    lines = [f"# Sample of the imported dataset ({len(examples)} of {total} rows)", "",
             "Read it before the first training: this is what the model would learn from.", ""]
    for example in examples:
        lines += [f"## {example.get('id', '')}", ""]
        if "text" in example:
            lines += [example["text"][:SAMPLE_CHARS], ""]
            continue
        for message in example["messages"]:
            lines += [f"**{message['role']}**: {(message.get('content') or '')[:SAMPLE_CHARS]}", ""]
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Card, manifest, report
# --------------------------------------------------------------------------- #

def card_text(name: str, folder: Path, counts: dict, leak: dict | None, licence: dict | None, report: dict) -> str:
    views = {split: JsonlView(folder / SPLIT_FILES[split], counts[split]) for split in SPLIT_FILES}
    files = {split: [folder / SPLIT_FILES[split]] for split in SPLIT_FILES}
    text = datasets.card(name, views, files, leak, licence=licence)
    tokens = report.get("tokens") or {}
    lines = ["", "## Import", "", f"Format: {report['format']['detected']} ({report['format']['evidence']}); "
             f"kind: {report['format']['kind']}.", "", "| source | bytes | sha256 |", "|---|---|---|",
             *[f"| {s['path']} | {s['bytes']} | {s['sha256'][:16]} |" for s in report["sources"]], "",
             f"Rows: {report['rows']['read']} read, {report['rows']['kept']} kept, {report['rows']['dropped']} "
             f"dropped. Split: {report['splits']['method']}.", ""]
    for reason, value in report["rows"]["dropped_by_reason"].items():
        lines.append(f"- dropped, {reason}: {value['count']}")
    if tokens.get("rows"):
        lines += ["", f"Tokens ({tokens['method']}): min {tokens['min']}, median {tokens['median']:g}, p95 "
                  f"{tokens['p95']:g}, max {tokens['max']}; {tokens['over_max_seq_total']} rows over "
                  f"{tokens['max_seq']}."]
    lines += ["", "```json", json.dumps(report["options"], indent=1, sort_keys=True), "```", ""]
    return text + "\n".join(lines)


def dataset_version(folder: Path) -> str:
    """sha256 over train.jsonl + validation.jsonl (name + content of each): trajectory_dataset.py's formula,
    streamed."""
    digest = hashlib.sha256()
    for name in (TRAIN, VALIDATION):
        digest.update(name.encode() + b"\0")
        with (folder / name).open("rb") as handle:
            for block in iter(lambda: handle.read(BLOCK), b""):
                digest.update(block)
        digest.update(b"\0")
    return digest.hexdigest()


def write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    owner_only(path)


def write_text(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    owner_only(path)


def write_manifest(folder: Path, key: str, report: dict) -> dict:
    hashed = {name: file_sha256(folder / name) for name in (TRAIN, VALIDATION, SAMPLE, CARD)}
    for name in (TRAIN, VALIDATION):
        owner_only(folder / name)
    manifest = {"import_key": key, "kind": report["format"]["kind"], "converter": report["converter"],
                "created": report["created"], "sources": report["sources"], "options": report["options"],
                "counts": report["splits"], "files": hashed, "dataset_version": dataset_version(folder)}
    write_json(folder / MANIFEST, manifest)
    return manifest
