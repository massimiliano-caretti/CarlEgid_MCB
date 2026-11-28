from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Plan:
    source: Path
    dest: Path
    keep: int
    excludes: list[str] = field(default_factory=list)
    dry_run: bool = False

    def included(self, names: list[str]) -> list[str]:
        return [n for n in names if not any(fnmatch.fnmatch(n, pattern) for pattern in self.excludes)]

    def describe(self) -> str:
        mode = "DRY RUN" if self.dry_run else "BACKUP"
        excludes = ", ".join(self.excludes) if self.excludes else "none"
        return f"{mode}: {self.source} -> {self.dest} (keep {self.keep}, exclude: {excludes})"
