"""
The samplers: a category with weights, a number in a range, items picked from a list (uniform or weighted). Each draw
is a function of the recipe's seed, the block's id and the row's index only, so a row is the same in a preview, a
full run and a resumed run, whatever order the rows were made in.
"""

from __future__ import annotations

import hashlib
import random


def row_seed(seed: int, block: str, row: int) -> int:
    """A 63-bit seed for one block of one row (also the seed of its model call)."""
    digest = hashlib.blake2b(f"{seed}\0{block}\0{row}".encode(), digest_size=8).digest()
    return int.from_bytes(digest, "little") >> 1


def _random(seed: int, block: str, row: int) -> random.Random:
    return random.Random(row_seed(seed, block, row))


def category(values, seed: int, block: str, row: int) -> str:
    """values: a list (equal weights) or {value: weight}."""
    if isinstance(values, dict):
        names, weights = list(values), [float(w) for w in values.values()]
    else:
        names, weights = list(values), None
    return str(_random(seed, block, row).choices(names, weights=weights, k=1)[0])


def number(low: float, high: float, integer: bool, decimals: int, seed: int, block: str, row: int) -> float | int:
    draw = _random(seed, block, row)
    if integer:
        return draw.randint(int(low), int(high))
    return round(draw.uniform(float(low), float(high)), int(decimals))


def pick(values: list, weights: list | None, count: int, seed: int, block: str, row: int) -> str | list[str]:
    """One item (count 1) or `count` different items in the order drawn."""
    draw = _random(seed, block, row)
    names = [str(v) for v in values]
    if count == 1:
        return draw.choices(names, weights=weights, k=1)[0]
    if not weights:
        return draw.sample(names, count)
    chosen, pool, left = [], list(names), [float(w) for w in weights]
    for _ in range(count):                                  # weighted, without replacement
        index = draw.choices(range(len(pool)), weights=left, k=1)[0]
        chosen.append(pool.pop(index))
        left.pop(index)
    return chosen
