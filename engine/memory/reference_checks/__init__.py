"""
Memories checked before use (SG-8): a memory that names a file, a function, a setting, a program or a local address
is checked before it reaches the model, and a stale reference is marked there and offered in the memory panel for
update, deletion or ignore.

    extract.py    the checkable references of a text (data: patterns.py)
    probes.py     the probes: files, functions in their file or module, settings values, programs, local addresses
    checker.py    the cache, the turn's marking (for_turn) and the memory panel's report
    ignored.py    the stale references a user chose to ignore, per memory and text

The entry points below load the package at their first call: its patterns cost ~5 ms to compile, never at start-up.
"""

from __future__ import annotations


async def for_turn(*args, **kwargs) -> list[dict]:
    """checker.for_turn: the memories of a turn with their stale references marked."""
    from engine.memory.reference_checks.checker import for_turn as marked_for_turn

    return await marked_for_turn(*args, **kwargs)


async def report(*args, **kwargs) -> dict:
    """checker.report: the memory panel's stale and unchecked references."""
    from engine.memory.reference_checks.checker import report as panel_report

    return await panel_report(*args, **kwargs)


def ignore(*args, **kwargs) -> str:
    """checker.ignore: a memory's stale references ignored for its current text."""
    from engine.memory.reference_checks.checker import ignore as ignore_for_text

    return ignore_for_text(*args, **kwargs)


__all__ = ["for_turn", "ignore", "report"]
