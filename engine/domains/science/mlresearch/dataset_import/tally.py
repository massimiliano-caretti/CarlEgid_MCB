"""The counts of an import: every row read, kept or dropped with its reason (a few examples each), and warnings."""

from __future__ import annotations

from collections import Counter

MAX_EXAMPLES = 10


class Tally:
    def __init__(self) -> None:
        self.read = 0                      # records read from the sources (the row range counts these)
        self.before_start = 0              # read but before the range's start
        self.stopped_at_end = False        # the range's end was reached: the rest was not read
        self.kept = 0
        self.empty_turns = 0
        self.reasons: dict[str, int] = Counter()
        self.examples: dict[str, list[dict]] = {}
        self.warnings: list[str] = []

    def drop(self, reason: str, source: str, row: int, unit: str = "row") -> None:
        """One dropped row (unit "row": its record number in the file; "line": a line that is no record)."""
        self.reasons[reason] += 1
        examples = self.examples.setdefault(reason, [])
        if len(examples) < MAX_EXAMPLES:
            examples.append({"source": source, unit: row})

    def warn(self, text: str) -> None:
        if text not in self.warnings:
            self.warnings.append(text)

    @property
    def dropped(self) -> int:
        return sum(self.reasons.values())

    def role_order_errors(self) -> int:
        return sum(count for reason, count in self.reasons.items() if reason.startswith("role order"))

    def to_dict(self) -> dict:
        return {"read": self.read, "before_start": self.before_start, "stopped_at_range_end": self.stopped_at_end,
                "kept": self.kept, "dropped": self.dropped, "empty_turns": self.empty_turns,
                "role_order_errors": self.role_order_errors(),
                "dropped_by_reason": {reason: {"count": count, "examples": self.examples.get(reason, [])}
                                      for reason, count in sorted(self.reasons.items(), key=lambda kv: -kv[1])}}
