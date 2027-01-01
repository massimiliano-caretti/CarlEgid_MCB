"""
A long file of a nightly batch job processed in parts (2026-11-14, a known limitation: "long files cut, not
chunked"): batch_jobs.max_parts_per_file > 1 splits the text into parts that each fit the call (at paragraph, then
line, then sentence boundaries), each part is processed with the job's instruction, then the parts' results become one:
in order for a translation, through one more call that combines them for every other preset.

  split(text, size, most)          (parts of at most `size` characters, True when text was left beyond `most` parts)
  part_prompt(instruction, name, part, index, count)    the prompt of one part
  combine_prompt(instruction, name, results)            the prompt that makes one answer of the parts' results
  joins_in_order(preset)                                True: the results are concatenated, no combining call

max_parts_per_file 1 (the default) = as before: the file is cut to its first part.
"""

from __future__ import annotations

import re

BOUNDARIES = (re.compile(r"\n\s*\n"), re.compile(r"\n"), re.compile(r"(?<=[.!?…])\s+"))
IN_ORDER = frozenset({"translate"})


def _cut_at(text: str, size: int) -> int:
    """Where to end a part of at most `size` characters: the last boundary inside it (paragraph first)."""
    if len(text) <= size:
        return len(text)
    window = text[:size]
    for boundary in BOUNDARIES:
        ends = [match.end() for match in boundary.finditer(window)]
        if ends and ends[-1] >= size // 2:                # never a tiny part for the sake of a boundary
            return ends[-1]
    return size


def split(text: str, size: int, most: int) -> tuple[list[str], bool]:
    size, most = max(1, int(size)), max(1, int(most))
    parts: list[str] = []
    rest = text
    while rest and len(parts) < most:
        end = _cut_at(rest, size)
        piece, rest = rest[:end].strip(), rest[end:]
        if piece:
            parts.append(piece)
    return parts, bool(rest.strip())


def part_prompt(instruction: str, name: str, part: str, index: int, count: int) -> str:
    return (f"{instruction}\n\nFile: {name} (part {index} of {count}: apply the instruction to this part only)\n"
            f"<document>\n{part}\n</document>")


def combine_prompt(instruction: str, name: str, results: list[str]) -> str:
    joined = "\n\n".join(f"<part n=\"{index}\">\n{result}\n</part>" for index, result in enumerate(results, 1))
    return (f"{instruction}\n\nFile: {name}. It was too long for one call: the instruction was applied to each of its "
            f"{len(results)} parts in order, with these results. Make them ONE answer to the instruction for the whole "
            f"file (no repetitions, no mention of the parts):\n{joined}")


def joins_in_order(preset: str) -> bool:
    return preset in IN_ORDER


__all__ = ["combine_prompt", "joins_in_order", "part_prompt", "split"]
