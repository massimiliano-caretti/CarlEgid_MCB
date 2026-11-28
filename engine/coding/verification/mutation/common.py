"""Mutants and the mutation report."""

from __future__ import annotations

import ast
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable


from engine.coding.verification import check_status

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.verification.mutation.py_sites import python_mutants
    from engine.coding.verification.mutation.js_sites import js_code_spans, js_mutants
    from engine.coding.verification.mutation.tester import MutationTester, mutants_for

logger = logging.getLogger("engine.coding.verification.mutation")

Executor = Callable[[list[str], Path, float, dict[str, str]], Awaitable[tuple[int, str]]]

DEFAULT_MAX_MUTANTS = 20
DEFAULT_BUDGET_S = 180.0
MIN_RUN_S = 5.0
PY_SUFFIXES = {".py"}
JS_SUFFIXES = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts"}
NO_MUTATE = "pragma: no mutate"
KILLED, SURVIVED, TIMEOUT, PENDING = "killed", "survived", "timeout", "pending"
ERROR = "error"                        # the tests could not run on the mutant: no proof either way (not in the score)


@dataclass
class Mutant:
    file: str
    line: int
    operator: str                      # comparison | boolean | arithmetic | constant | return | statement | condition
    description: str                   # "`a < b` -> `a <= b`"
    source: str = field(repr=False, default="")    # the whole mutated file
    status: str = PENDING
    seconds: float = 0.0

    def text(self) -> str:
        return f"{self.file}:{self.line}: {self.description}"

    def to_dict(self) -> dict:
        return {"file": self.file, "line": self.line, "operator": self.operator, "mutation": self.description,
                "status": self.status}


@dataclass
class MutationReport:
    mutants: list[Mutant] = field(default_factory=list)       # the ones that ran
    generated: int = 0                                         # before the cap
    not_run: str = ""                                          # English reason ("" = it ran)
    tests: list[str] = field(default_factory=list)             # the selection that was run
    duration_s: float = 0.0
    skipped: int = 0                                           # mutants not run (budget)
    timed_out: bool = False                                    # not_run because the unmutated tests timed out

    @property
    def status(self) -> str:
        """passed | findings | timeout | not_run (check_status): a verdict only when a mutant was killed or survived."""
        if self.not_run:
            return check_status.TIMEOUT if self.timed_out else check_status.NOT_RUN
        if self.survivors:
            return check_status.FINDINGS
        if self.killed:
            return check_status.PASSED
        return check_status.TIMEOUT if self.skipped else check_status.NOT_RUN    # no mutant gave a verdict

    def no_verdict(self) -> str:
        """Why mutants ran without a verdict ("" when there is one or nothing ran at all)."""
        if self.not_run or self.score is not None:
            return ""
        errors = sum(m.status == ERROR for m in self.mutants)
        return (f"no mutant gave a verdict ({errors} could not be tested, {self.skipped} not run for lack of time)")

    @property
    def killed(self) -> list[Mutant]:
        return [m for m in self.mutants if m.status in (KILLED, TIMEOUT)]

    @property
    def timeouts(self) -> int:
        """Mutants counted as killed because their tests did not finish (shown apart from the failing ones)."""
        return sum(m.status == TIMEOUT for m in self.mutants)

    @property
    def survivors(self) -> list[Mutant]:
        return [m for m in self.mutants if m.status == SURVIVED]

    @property
    def score(self) -> float | None:
        ran = len(self.killed) + len(self.survivors)
        return len(self.killed) / ran if ran else None

    def to_dict(self) -> dict:
        score = self.score
        return {"score": None if score is None else round(score, 3), "total": len(self.mutants),
                "killed": len(self.killed), "survived": len(self.survivors),
                "timeouts": self.timeouts,
                "errors": sum(m.status == ERROR for m in self.mutants), "generated": self.generated,
                "skipped": self.skipped, "surviving": [m.to_dict() for m in self.survivors[:20]],
                "tests": list(self.tests[:10]), "not_run": self.not_run, "duration_s": round(self.duration_s, 2),
                "status": self.status}

    def finding(self):
        from engine.coding.verification import findings as F

        survivors = self.survivors
        if not survivors:
            return None
        lines: dict[str, list[int]] = {}
        for mutant in survivors:
            lines.setdefault(mutant.file, []).append(mutant.line)
        return F.surviving_mutants([m.text() for m in survivors[:20]], lines, self.score)

    def text_for_model(self) -> str:
        if self.not_run:
            return f"Mutation testing not run: {self.not_run}"
        if self.no_verdict():                                  # never "every mutant was caught" (review F111)
            return f"Mutation testing of the changed lines: {self.no_verdict()}."
        score = self.score
        head = (f"Mutation testing of the changed lines: {len(self.killed)} of {len(self.mutants)} mutants caught by the "
                f"tests" + (f" (score {score:.0%})" if score is not None else "") + f"; tests run: {', '.join(self.tests[:6]) or 'whole suite'}.")
        if self.timeouts:
            head += (f" {self.timeouts} of the caught mutant(s) made the tests time out instead of fail (counted as "
                     f"caught: the change broke something, but no assertion pointed at it).")
        if self.skipped:
            head += f" {self.skipped} more mutant(s) not run (budget)."
        if not self.survivors:
            return head + " Every mutant was caught."
        return head + "\nThe tests do not catch these changes of the code:\n" + "\n".join(
            f"- {m.text()}" for m in self.survivors[:15])

    def note_for_model(self) -> str:
        """Note given once at "thorough" to strengthen the tests ("" when there is nothing to say)."""
        if not self.survivors:
            return ""
        return ("[Mutation testing of your changes] " + self.text_for_model() +
                "\nStrengthen the tests so that each of these changes makes a test fail (assert the exact values, "
                "boundaries and branches). Change only the tests unless the code is wrong; do not weaken the code.")


# --------------------------------------------------------------------------- #
# Python mutants (ast)
# --------------------------------------------------------------------------- #

COMPARE_SWAP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq,
                ast.Is: ast.IsNot, ast.IsNot: ast.Is, ast.In: ast.NotIn, ast.NotIn: ast.In}
BINOP_SWAP = {ast.Add: ast.Sub, ast.Sub: ast.Add}


# --------------------------------------------------------------------------- #
# JavaScript / TypeScript mutants (careful token level)
# --------------------------------------------------------------------------- #

REGEX_PRECEDERS = set("(,=:[!&|?{};+-*%<>~^")
REGEX_KEYWORDS = {"return", "typeof", "case", "do", "else", "in", "of", "new", "delete", "void", "throw", "instanceof", "yield", "await"}


JS_OPERATORS = (
    ("comparison", re.compile(r"===|!==|(?<![=!<>])==(?!=)|!=(?!=)"),
     {"===": "!==", "!==": "===", "==": "!=", "!=": "=="}),
    ("comparison", re.compile(r"(?<=\s)(<=|>=|<|>)(?=\s)"), {"<": "<=", "<=": "<", ">": ">=", ">=": ">"}),
    ("boolean", re.compile(r"&&|\|\|"), {"&&": "||", "||": "&&"}),
    ("constant", re.compile(r"\b(true|false)\b"), {"true": "false", "false": "true"}),
    ("constant", re.compile(r"(?<![\w.$])\d+(?![\w.$])"), None),
)
JS_RETURN = re.compile(r"\breturn\s+([^;{}\n]+?);\s*$")


__all__ = ["DEFAULT_BUDGET_S", "DEFAULT_MAX_MUTANTS", "Mutant", "MutationReport", "MutationTester", "js_code_spans",
           "js_mutants", "mutants_for", "python_mutants"]
