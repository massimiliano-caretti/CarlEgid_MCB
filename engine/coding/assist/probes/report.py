"""
Findings and report of the runtime probes (shared by edge_cases.py, complexity.py, differential.py and runner.py).

    report.findings        [ProbeFinding]: kind edge_crash | timeout | nan_result | complexity | behaviour_change
    report.note(1500)      compact English text for the model ("" when nothing was probed)
    report.to_dict()       card data
    report.skipped         ["calc.py:Parser.feed: needs an instance", ...]

Order in the note: warnings first (crashes, timeouts, super-linear growth), then the behaviour changes of the turn
(information: a bug fix changes behaviour on purpose), then the remaining information; the budget is never exceeded
("(+N more)" closes a cut list).
"""

from __future__ import annotations

from dataclasses import dataclass, field

EDGE_CRASH, TIMEOUT, NAN_RESULT, COMPLEXITY, BEHAVIOUR_CHANGE = (
    "edge_crash", "timeout", "nan_result", "complexity", "behaviour_change")
WARNING, INFO = "warning", "info"
TAGS = {EDGE_CRASH: "CRASH", TIMEOUT: "TIMEOUT", NAN_RESULT: "NAN", COMPLEXITY: "SLOW", BEHAVIOUR_CHANGE: "CHANGED"}
DEFAULT_NOTE_CHARS = 1500


@dataclass
class ProbeFinding:
    kind: str
    severity: str                        # warning | info
    function: str                        # "calc.py:first"
    text: str                            # one line, without the tag
    input: str = ""                      # the call that shows it ("first([])")
    line: int | None = None              # line of the function where it happened
    count: int = 1                       # inputs with the same outcome
    typed: bool = False                  # crash on inputs whose types come from annotations / defaults (not guessed)

    def line_text(self) -> str:
        return f"- {TAGS.get(self.kind, self.kind.upper())} {self.text}"

    def to_dict(self) -> dict:
        return {"kind": self.kind, "severity": self.severity, "function": self.function, "text": self.text,
                "input": self.input, "line": self.line, "count": self.count, "typed": self.typed}


@dataclass
class ProbeReport:
    findings: list[ProbeFinding] = field(default_factory=list)
    probed: list[str] = field(default_factory=list)          # function ids that ran
    summaries: dict[str, str] = field(default_factory=dict)  # id -> "edge: 14 inputs, 1 crash; growth ~O(n)"
    skipped: list[str] = field(default_factory=list)         # "id: reason"
    not_run: str = ""                                         # why nothing ran ("" = it ran)
    duration_s: float = 0.0
    stopped: str = ""                                         # the probe process stopped early (budget)
    sandbox: dict = field(default_factory=dict)

    @property
    def has_findings(self) -> bool:
        return bool(self.findings)

    @property
    def warnings(self) -> list[ProbeFinding]:
        return [f for f in self.findings if f.severity == WARNING]

    @property
    def confident_warnings(self) -> list[ProbeFinding]:
        """Crashes on clearly typed inputs: the only findings that may send the model back at the end of a turn."""
        return [f for f in self.findings if f.severity == WARNING and f.kind == EDGE_CRASH and f.typed]

    def _ordered(self) -> tuple[list[ProbeFinding], list[ProbeFinding], list[ProbeFinding]]:
        warnings = [f for f in self.findings if f.severity == WARNING]
        changes = [f for f in self.findings if f.kind == BEHAVIOUR_CHANGE and f.severity != WARNING]
        infos = [f for f in self.findings if f.severity != WARNING and f.kind != BEHAVIOUR_CHANGE]
        return warnings, changes, infos

    def note(self, budget_chars: int = DEFAULT_NOTE_CHARS, verbose: bool = False) -> str:
        """
        Compact text for the model. verbose (the tool): also the per-function summary and the skipped functions.
        Without findings and not verbose: one short line (or "" when nothing ran).
        """
        if not self.probed:
            if self.not_run and verbose:
                return _fit([f"Runtime probes not run: {self.not_run}"] + self._skipped_lines(), budget_chars)
            return ""
        names = ", ".join(self.probed[:6]) + (f" (+{len(self.probed) - 6})" if len(self.probed) > 6 else "")
        head = f"Runtime probes (executed in the sandbox) on {len(self.probed)} changed function(s): {names}"
        warnings, changes, infos = self._ordered()
        lines = [head]
        lines += [f.line_text() for f in warnings]
        if changes:
            lines.append("Behaviour changes of this turn (old -> new): confirm each is intended:")
            lines += [f"- {f.text}" for f in changes]
        lines += [f.line_text() for f in infos]
        if not self.findings:
            lines.append("No crash on edge inputs, no timeout, no super-linear growth, no behaviour change found.")
        if verbose:
            lines += [f"  {name}: {text}" for name, text in self.summaries.items() if text]
            lines += self._skipped_lines()
        if self.stopped:
            lines.append(f"(Probes stopped early: {self.stopped}; some inputs were not run.)")
        return _fit(lines, budget_chars)

    def _skipped_lines(self) -> list[str]:
        if not self.skipped:
            return []
        shown = "; ".join(self.skipped[:5]) + (f"; +{len(self.skipped) - 5} more" if len(self.skipped) > 5 else "")
        return [f"Not probed: {shown}"]

    def to_dict(self) -> dict:
        return {"findings": [f.to_dict() for f in self.findings], "probed": list(self.probed),
                "summaries": dict(self.summaries), "skipped": list(self.skipped), "not_run": self.not_run,
                "duration_s": round(self.duration_s, 2), "stopped": self.stopped, "sandbox": dict(self.sandbox)}


def _fit(lines: list[str], budget: int) -> str:
    """Whole lines within the budget; a cut list ends with "(+N more)"."""
    budget = max(200, int(budget or DEFAULT_NOTE_CHARS))
    kept, used = [], 0
    for index, line in enumerate(lines):
        line = line if len(line) <= 400 else line[:399] + "…"
        rest = len(lines) - index
        reserve = 16 if rest > 1 else 0
        if used + len(line) + 1 + reserve > budget:
            kept.append(f"(+{rest} more)")
            break
        kept.append(line)
        used += len(line) + 1
    return "\n".join(kept)
