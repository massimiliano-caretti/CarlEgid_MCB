"""
The case of the Linux technician: what was checked on which machine, what each check established, the likely causes
ranked with the evidence for and against them, the proposed fix and its verification.

A check ends in ONE of five states, never a guess:
  confirmed     the check ran and established the fact
  absent        the check ran and the thing is not there (no device, no node, module not loaded)
  denied        the check could not read what it needs (permission denied: the evidence is the refusal)
  tool_missing  the program the check needs is not installed (named with its package)
  inconclusive  the check ran but its result does not decide (timed out, unreadable output, consent not given)

render() puts the outcome and the next step first, the details (hypotheses, checks, sources) after.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

CONFIRMED, ABSENT, DENIED, TOOL_MISSING, INCONCLUSIVE = "confirmed", "absent", "denied", "tool_missing", "inconclusive"
STATES = (CONFIRMED, ABSENT, DENIED, TOOL_MISSING, INCONCLUSIVE)
# the outcome of a case
DIAGNOSED, RESOLVED, NOT_RESOLVED, WAITING, NO_FAULT = (
    "diagnosed", "resolved and verified", "not resolved", "waiting for the owner", "no fault found here")
MAX_DETAIL = 600


# --------------------------------------------------------------------------- #
# Checks and hypotheses
# --------------------------------------------------------------------------- #

@dataclass
class Check:
    id: str                                   # stable key: the verification repeats the same check
    what: str                                 # what was checked, in plain words
    state: str                                # one of STATES
    detail: str = ""                          # the observation (or why it did not decide)
    source: str = ""                          # the command or file behind it
    host: str = "engine"                      # the machine the evidence belongs to

    def line(self) -> str:
        source = f" [{self.source}]" if self.source else ""
        return f"{self.what}: {self.state.upper()}" + (f" — {_cut(self.detail)}" if self.detail else "") + source


@dataclass
class Hypothesis:
    cause: str                                # stable cause id (webcam.CAUSES)
    title: str
    score: int                                # 0-100: how well the evidence supports it
    evidence: list[str] = field(default_factory=list)
    against: list[str] = field(default_factory=list)
    tells_apart: str = ""                     # the check that would confirm or rule it out
    action: dict | None = None                # the typed action that fixes it (actions.TypedAction.to_dict)


@dataclass
class Case:
    kind: str                                 # webcam, ...
    target: dict[str, Any] = field(default_factory=dict)     # host.HostProfile.to_dict()
    limits: list[str] = field(default_factory=list)          # access limits of this run (no rights, no consent...)
    checks: list[Check] = field(default_factory=list)
    hypotheses: list[Hypothesis] = field(default_factory=list)
    outcome: str = DIAGNOSED
    next_step: str = ""
    verification: list[str] = field(default_factory=list)    # the earlier failing check, re-run, and its result
    data: dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------ recording
    def check(self, id: str, what: str, state: str, detail: str = "", source: str = "", host: str = "engine") -> Check:
        if state not in STATES:
            raise ValueError(f"unknown check state {state!r}")
        item = Check(id, what, state, detail, source, host)
        self.checks = [c for c in self.checks if c.id != id] + [item]
        return item

    def state_of(self, id: str) -> str:
        return next((c.state for c in self.checks if c.id == id), "")

    def limit(self, text: str) -> None:
        if text not in self.limits:
            self.limits.append(text)

    def rank(self) -> None:
        self.hypotheses = sorted((h for h in self.hypotheses if h.score > 0), key=lambda h: (-h.score, h.cause))

    @property
    def top(self) -> Hypothesis | None:
        return self.hypotheses[0] if self.hypotheses else None

    # ------------------------------------------------------------------ output
    def render(self) -> str:
        host = self.target.get("label") or "this computer"
        lines = [f"[technician case: {self.kind} on {host}]", f"OUTCOME: {self.outcome.upper()}"]
        if self.next_step:
            lines.append(f"NEXT STEP: {self.next_step}")
        lines += [f"Verification: {item}" for item in self.verification]
        if self.hypotheses:
            lines.append("Likely causes, most likely first:")
            for index, item in enumerate(self.hypotheses[:6], 1):
                lines.append(f"{index}. {item.title} (score {item.score}/100)")
                lines += [f"   + {_cut(text)}" for text in item.evidence[:6]]
                lines += [f"   - {_cut(text)}" for text in item.against[:4]]
                if item.tells_apart:
                    lines.append(f"   tells it apart: {_cut(item.tells_apart)}")
                if item.action:
                    lines += [f"   {line}" for line in _action_lines(item.action)]
        lines.append("Checks:")
        lines += [f"- {check.line()}" for check in self.checks]
        if self.limits:
            lines.append("Limits of this diagnosis: " + "; ".join(self.limits))
        if self.target:
            facts = ", ".join(f"{key} {value}" for key, value in self.target.items()
                              if key not in ("label", "boot_id") and value not in ("", None, [], False))
            lines.append(f"Machine: {facts}")
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Case":
        case = cls(kind=str(data.get("kind") or ""))
        for key in ("target", "data"):
            setattr(case, key, dict(data.get(key) or {}))
        for key in ("limits", "verification"):
            setattr(case, key, [str(item) for item in data.get(key) or []])
        case.outcome, case.next_step = str(data.get("outcome") or DIAGNOSED), str(data.get("next_step") or "")
        case.checks = [Check(**item) for item in data.get("checks") or [] if isinstance(item, dict)]
        case.hypotheses = [Hypothesis(**item) for item in data.get("hypotheses") or [] if isinstance(item, dict)]
        return case


def _action_lines(action: dict) -> list[str]:
    head = f"FIX ({action.get('kind')}): {action.get('effect', '')}"
    lines = [head, f"command: {action.get('command', '')}", f"undo: {action.get('undo', '')}"]
    if action.get("needs_root"):
        lines.append("needs administrator rights: CarlEgid NEVER runs it; give the owner this command to run in a "
                     "terminal, with why")
    elif action.get("via"):
        lines.append(f"runs only after the owner's explicit confirmation: call {action['via']}")
    else:
        lines.append("no typed fix runs it from CarlEgid: give the owner this command (no administrator rights)")
    if action.get("after"):
        lines.append(f"after it: {action['after']}")
    return lines


def _cut(text: str, limit: int = MAX_DETAIL) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"
