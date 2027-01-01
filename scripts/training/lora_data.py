"""
The facts of a training dataset (train_lora.py's plan; torch-free): how many examples, how long (characters / 3.5 as
tokens), and (FEAT-10) the most images one example shows. Moved out of train_lora.py, which re-exports both names.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

CHARS_PER_TOKEN = 3.5


@dataclass
class DatasetFacts:
    train: int = 0
    validation: int = 0
    p95_tokens: int = 0
    max_tokens: int = 0
    images: int = 0                          # FEAT-10: the most images in one example (lora_vision.py)


def dataset_facts(data_dir: Path) -> DatasetFacts:
    from lora_vision import images_in

    facts = DatasetFacts()
    lengths = []
    for name in ("train.jsonl", "validation.jsonl"):
        path = Path(data_dir) / name
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            if name == "train.jsonl":
                facts.train += 1
            else:
                facts.validation += 1
            lengths.append(int(len(line) / CHARS_PER_TOKEN))
            if '"image' in line:                                   # cheap: only lines that can name an image
                facts.images = max(facts.images, images_in(line))
    if lengths:
        lengths.sort()
        facts.p95_tokens = lengths[min(len(lengths) - 1, int(0.95 * len(lengths)))]
        facts.max_tokens = lengths[-1]
    return facts
