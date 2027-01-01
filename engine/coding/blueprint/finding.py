"""
One finding of a check: what is wrong, how much it matters, where. Sorted the same way every time.

Severities, from the worst: "stop" (nothing should be built until it is settled: a cycle, an open question, an id
used twice), "high" (the work will miss something: a need with no step), "medium", "low" (wording).
"""

from __future__ import annotations

from dataclasses import dataclass

SEVERITIES = ("stop", "high", "medium", "low")
RANK = {name: position for position, name in enumerate(SEVERITIES)}


@dataclass(frozen=True)
class Finding:
    severity: str
    code: str                    # e.g. "need.no_scenario", "steps.cycle", "charter.no_import"
    subject: str                 # the id or path it is about ("N-03", "S-02+S-05", "src/app.py")
    message: str

    def to_dict(self) -> dict:
        return {"severity": self.severity, "code": self.code, "subject": self.subject, "message": self.message}

    def key(self) -> tuple:
        return RANK.get(self.severity, len(SEVERITIES)), self.code, self.subject, self.message


def ordered(findings: list[Finding]) -> list[Finding]:
    return sorted(dict.fromkeys(findings), key=Finding.key)


__all__ = ["Finding", "RANK", "SEVERITIES", "ordered"]
