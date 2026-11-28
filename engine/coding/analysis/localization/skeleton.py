"""Skeletons (signatures and docstrings) of the candidate files."""

from __future__ import annotations



from engine.coding.analysis.localization.model import (
    SKELETON_FILES,
    SKELETON_FILE_CHARS,
    SKELETON_MAX_SYMBOLS,
    SKELETON_TOTAL_CHARS,
)
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.analysis.localization.ranking import ProjectFacts


# --------------------------------------------------------------------------- #
# Step 2: skeletons and symbol picks
# --------------------------------------------------------------------------- #

def skeleton(facts: ProjectFacts, path: str, max_chars: int = SKELETON_FILE_CHARS,
             max_symbols: int = SKELETON_MAX_SYMBOLS) -> str:
    """Compact skeleton of a file: one line per symbol (line range, signature, first docstring line), bounded."""
    symbols = sorted(facts.symbols_of(path), key=lambda s: (s.start, s.name))
    lines = [f"### {path}"]
    used = len(lines[0])
    for count, symbol in enumerate(symbols):
        depth = symbol.name.count(".")
        signature = " ".join((symbol.signature or f"{symbol.kind} {symbol.name.split('.')[-1]}").split())[:140]
        doc = f" - {' '.join(symbol.doc.split())[:80]}" if symbol.doc else ""
        line = f"{'  ' * depth}L{symbol.start}-{symbol.end} {signature}{doc}"
        if count >= max_symbols or used + len(line) + 1 > max_chars - 30:
            lines.append(f"  ... {len(symbols) - count} more symbols")
            break
        lines.append(line)
        used += len(line) + 1
    if len(lines) == 1:
        lines.append("  (no functions or classes found)")
    return "\n".join(lines)[:max_chars]


def skeletons(facts: ProjectFacts, paths: list[str], total_chars: int = SKELETON_TOTAL_CHARS) -> str:
    parts: list[str] = []
    budget = total_chars
    for path in paths[:SKELETON_FILES]:
        if budget < 200:
            break
        text = skeleton(facts, path, min(SKELETON_FILE_CHARS, budget))
        parts.append(text)
        budget -= len(text) + 2
    return "\n\n".join(parts)
