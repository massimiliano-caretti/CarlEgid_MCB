"""
A vLLM start refused for lack of KV-cache memory, started once more at the length vLLM says fits.

vLLM measures what the card has left after the weights, its activations and CUDA graphs. When that cannot hold one
request of --max-model-len it exits with "... the estimated maximum model length is N": on this card, at this moment
(another program's VRAM, the desktop), the same start fits at N. refit() gives the command line with
--max-model-len N rounded down to a multiple of STEP (added when the command has none). It gives nothing when the log
has no such estimate, when the estimate is below MIN_LEN (a context that small is not worth serving: the start fails
as before) or when it is not smaller than the length already asked.

lifecycle.py uses it once per start, for vLLM only; a command line that started is never changed. The model list then
reports the smaller max_model_len, so the context CarlEgid counts is the one served.
"""

from __future__ import annotations

import re
from pathlib import Path

ESTIMATE = re.compile(r"estimated maximum model length is (\d+)")
FLAGS = ("--max-model-len", "--max_model_len")
STEP = 256
MIN_LEN = 2048
SCAN_BYTES = 256 * 1024                                # the end of the start's output: the refusal is near it


def estimated_length(log: Path, offset: int) -> int | None:
    """The length vLLM estimated in its output after `offset`, rounded down to STEP (None: none, or below MIN_LEN)."""
    try:
        with log.open("rb") as handle:
            handle.seek(max(offset, log.stat().st_size - SCAN_BYTES))
            text = handle.read().decode(errors="replace")
    except OSError:
        return None
    found = ESTIMATE.findall(text)
    if not found:
        return None
    length = int(found[-1]) // STEP * STEP
    return length if length >= MIN_LEN else None


def asked_length(argv: list[str]) -> int | None:
    """The --max-model-len of a command line (None: not given, or not a number)."""
    for index, token in enumerate(argv):
        value = ""
        if token in FLAGS and index + 1 < len(argv):
            value = argv[index + 1]
        elif token.startswith(tuple(flag + "=" for flag in FLAGS)):
            value = token.split("=", 1)[1]
        if value:
            return int(value) if value.isdigit() else None
    return None


def with_length(argv: list[str], length: int) -> list[str]:
    """`argv` with --max-model-len `length` (the given one replaced, else added at the end)."""
    out, skip, replaced = [], False, False
    for index, token in enumerate(argv):
        if skip:
            skip = False
        elif token in FLAGS and index + 1 < len(argv):
            out += [token, str(length)]
            skip = replaced = True
        elif token.startswith(tuple(flag + "=" for flag in FLAGS)):
            out.append(f"{token.split('=', 1)[0]}={length}")
            replaced = True
        else:
            out.append(token)
    return out if replaced else out + ["--max-model-len", str(length)]


def refit(argv: list[str], log: Path, offset: int) -> tuple[list[str], int] | None:
    """(the command line at the length that fits, that length), or None (see the module docstring)."""
    length = estimated_length(log, offset)
    if length is None:
        return None
    asked = asked_length(argv)
    if asked is not None and length >= asked:
        return None
    return with_length(argv, length), length


__all__ = ["MIN_LEN", "STEP", "asked_length", "estimated_length", "refit", "with_length"]
