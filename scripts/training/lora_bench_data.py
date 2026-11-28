"""
The fixed, offline dataset of the backend measurement (lora_backend_bench.py, I213 A6): chat examples built from
the repository's own documentation (docs/**/*.md), one per section ("what does section X of file Y say?" -> the
section's text), always the same ones in the same order. Then tokenised ONCE with the base model's chat template
(lora_worker.encode: the loss on the assistant turn only) and cut into fixed batches, so every backend, in every
Python, trains on exactly the same token ids.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HEADING = re.compile(r"^#{2,3} +(.+)$", re.MULTILINE)
MIN_CHARS, MAX_CHARS = 400, 2600


def sections(root: Path = ROOT) -> list[tuple[str, str, str]]:
    """(file, heading, body) of every docs section long enough, in a stable order."""
    found = []
    for path in sorted((root / "docs").rglob("*.md")):
        text = path.read_text(encoding="utf-8", errors="replace")
        marks = list(HEADING.finditer(text))
        for index, mark in enumerate(marks):
            end = marks[index + 1].start() if index + 1 < len(marks) else len(text)
            body = text[mark.end():end].strip()
            if len(body) >= MIN_CHARS:
                found.append((str(path.relative_to(root)), mark.group(1).strip(), body[:MAX_CHARS]))
    return found


def examples(count: int = 320, root: Path = ROOT) -> list[dict]:
    return [{"id": f"doc-{index}", "messages": [
        {"role": "user", "content": f"What does the section \"{heading}\" of {name} say?"},
        {"role": "assistant", "content": body}]} for index, (name, heading, body) in enumerate(sections(root)[:count])]


def batches(items: list[dict], batch: int, steps: int) -> list[list[dict]]:
    """The first steps x batch encoded items, in order (cycled when there are fewer)."""
    if not items:
        return []
    return [[items[(step * batch + row) % len(items)] for row in range(batch)] for step in range(steps)]


def prepare(model: str, out: Path, seq_len: int, batch: int, steps: int, count: int = 320) -> dict:   # pragma: no cover
    """Tokenises the examples in the training Python and writes the batches (token ids + labels) to `out`."""
    from transformers import AutoTokenizer

    from lora_worker import encode
    tokenizer = AutoTokenizer.from_pretrained(model, local_files_only=True)
    pad = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else tokenizer.eos_token_id
    items = encode(examples(count), tokenizer, seq_len)
    data = {"model": model, "seq_len": seq_len, "batch": batch, "pad_id": pad, "examples": len(items),
            "batches": batches(items, batch, steps)}
    Path(out).write_text(json.dumps(data), encoding="utf-8")
    return {key: value for key, value in data.items() if key != "batches"}
