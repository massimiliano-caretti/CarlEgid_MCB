"""
Seeds of the random-case generators (the property / fault-injection fuzz tests, T14 / AR-25).

Every generator draws from `fuzz_rng(name)`: a random.Random seeded from CARLEGID_FUZZ_SEED (a fixed default, so CI
always runs the same cases) mixed with the generator's name (each generator its own stream). Another seed:
CARLEGID_FUZZ_SEED=1234 pytest ...; CARLEGID_FUZZ_BUDGET=N runs N times more cases (a longer local run).
`seed_note(name)` is the line every failure message carries, so a failing case can be replayed exactly.
"""

from __future__ import annotations

import os
import random
import time
import zlib

DEFAULT_SEED = 20261112
SECONDS_PER_TEST = 5.0          # each generator stops drawing new cases after this (bounded time)


def base_seed() -> int:
    text = (os.environ.get("CARLEGID_FUZZ_SEED") or "").strip()
    try:
        return int(text) if text else DEFAULT_SEED
    except ValueError:
        return zlib.crc32(text.encode())


def budget() -> int:
    try:
        return max(1, int(os.environ.get("CARLEGID_FUZZ_BUDGET", "1") or 1))
    except ValueError:
        return 1


def seed_for(name: str) -> int:
    return base_seed() ^ zlib.crc32(name.encode())


def fuzz_rng(name: str) -> random.Random:
    return random.Random(seed_for(name))


def seed_note(name: str) -> str:
    return f"[fuzz {name}: CARLEGID_FUZZ_SEED={base_seed()} (stream seed {seed_for(name)})]"


def cases(count: int, seconds: float = SECONDS_PER_TEST):
    """range(count * budget()) that stops early once `seconds` have passed (each test stays bounded in time)."""
    deadline = time.monotonic() + seconds * budget()
    for index in range(count * budget()):
        if index and time.monotonic() > deadline:
            return
        yield index
