"""
Duplicates of an import, with the normalisation of mlresearch datasets.py (lower case, whitespace collapsed).

  exact   sha1 of the row's normalised comparison text: streamed, 20 bytes kept per row; the split is drawn from the
          same digest, so two exact copies always land in the same split and never leak from train into validation
  near    near_index.py (datasets.py's shingles, bands and exact Jaccard verification, computed lean)
"""

from __future__ import annotations

import hashlib
import json

from engine.domains.science.mlresearch import datasets


def comparison_text(example: dict) -> str:
    """What two rows are compared on: the text, or every message but the system prompt (with the tool calls)."""
    if "text" in example:
        return example["text"]
    parts = []
    for message in example["messages"]:
        if message["role"] == "system":
            continue
        parts.append(message.get("content") or "")
        parts += [json.dumps(call.get("function", call), sort_keys=True, ensure_ascii=False)
                  for call in message.get("tool_calls") or []]
    return "\n".join(parts)


def normalised(text: str) -> str:
    return datasets._text({"text": text}, ["text"])


def digest(norm: str) -> bytes:
    return hashlib.sha1(norm.encode()).digest()


def split_score(row_digest: bytes, seed: int) -> float:
    """A number in [0, 1) fixed by the row's content and the seed: below the ratio means validation."""
    mixed = hashlib.blake2b(row_digest, digest_size=8, salt=(seed % 2 ** 64).to_bytes(8, "little"))
    return int.from_bytes(mixed.digest(), "little") / 2.0 ** 64


def near_drops(pairs: list[tuple[int, int, float]]) -> set[int]:
    """The rows to drop so that no near pair is left: the later row of each pair whose earlier row is kept."""
    dropped: set[int] = set()
    for x, y, _ in sorted(pairs):
        if x not in dropped:
            dropped.add(y)
    return dropped
