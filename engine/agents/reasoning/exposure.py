"""
What the reasoning layer did on one turn (the data contract of RSN-M1's exposure counters and RSN-M3's inputs):
whether the turn was hard, whether the structure was asked and what came back, which methods matched, which were
refused and why, which one took the hint slot and how many tokens it cost. Recorded on the loop
(loop.reasoning_exposure) and as one "reasoning" event of the turn trace; nothing here changes a prompt.

The four failure kinds of RSN-M1 are told apart: no structure (absent or invalid), no method (nothing admissible),
bad choice and hint ignored (known only after the outcome: RSN-M1 fills outcome_failure and decision_changed).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

EXPOSURE_VERSION = 1
ABSENT, INVALID, VALID = "absent", "invalid", "valid"
NO_STRUCTURE, NO_METHOD, BAD_CHOICE, HINT_IGNORED = "no_structure", "no_method", "bad_choice", "hint_ignored"
FAILURE_KINDS = (NO_STRUCTURE, NO_METHOD, BAD_CHOICE, HINT_IGNORED)


@dataclass
class Exposure:
    hard: bool = False
    structure_requested: bool = False
    structure_status: str = ABSENT               # absent | invalid | valid
    structure_errors: list[str] = field(default_factory=list)
    features: dict[str, Any] = field(default_factory=dict)       # ProblemStructure.features() (versioned)
    matched: bool = False                                         # the method matcher ran (reasoning.method_hints)
    candidates: list[str] = field(default_factory=list)          # method@version whose signature matched
    admissible: list[str] = field(default_factory=list)          # every applicability condition held
    refused: dict[str, list[str]] = field(default_factory=dict)  # method@version -> failed condition ids
    chosen: str = ""                                              # method@version offered ("" = none)
    hint_sent: bool = False
    hint_source: str = ""
    hint_tokens: int = 0
    library_version: str = ""                                     # the method library's version (cards' ids@versions)
    decision_changed: bool | None = None                          # RSN-M1: did the hint change the model's plan
    outcome_failure: str = ""                                     # RSN-M1: bad_choice | hint_ignored, once known
    version: int = EXPOSURE_VERSION

    def failure_kind(self) -> str:
        """The failure kind known at the turn's start (no structure / no method), else the outcome's ("" = none)."""
        if self.structure_requested and self.structure_status != VALID:
            return NO_STRUCTURE
        if self.matched and not self.admissible:
            return NO_METHOD
        return self.outcome_failure if self.outcome_failure in FAILURE_KINDS else ""

    def to_dict(self) -> dict:
        return {**asdict(self), "failure_kind": self.failure_kind()}

    def line(self) -> str:
        """The trace event's one line."""
        parts = [f"structure {self.structure_status}"]
        if self.structure_errors:
            parts.append(f"{len(self.structure_errors)} schema problem(s)")
        if self.candidates:
            parts.append(f"methods admissible {len(self.admissible)}/{len(self.candidates)}")
        if self.refused:
            parts.append("refused " + ", ".join(sorted(self.refused)))
        if self.hint_sent:
            parts.append(f"hint {self.chosen} ({self.hint_tokens} tokens)")
        return "reasoning: " + "; ".join(parts)
