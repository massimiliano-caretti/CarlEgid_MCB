"""
Status of one deterministic check (static checks, security gate, mutation testing), shared by their cards:

  passed    the tool ran to the end and found nothing new
  findings  the tool ran to the end and reported something new (lint errors, insecure code, surviving mutants...)
  timeout   the tool started but did not finish in its time (no verdict)
  not_run   no verdict: the tool is missing, not applicable, out of budget, crashed or gave unreadable output

Only "passed" and "findings" are verdicts: "timeout" and "not_run" never count as a pass. When one tool runs
several times (one run per file), the statuses merge to the most telling one: findings > timeout > not_run > passed,
so a tool is "passed" only when every run of it passed.

    statuses: dict[str, str] = {}
    record(statuses, "ruff", PASSED)
    record(statuses, "ruff", status_of_reason("did not finish in 30 s"))     # -> "timeout"
"""

from __future__ import annotations

PASSED, FINDINGS, TIMEOUT, NOT_RUN = "passed", "findings", "timeout", "not_run"
TIMEOUT_REASON = "did not finish in"          # start of the reason the checks give for a run cut by its timeout
_RANK = {PASSED: 0, NOT_RUN: 1, TIMEOUT: 2, FINDINGS: 3}


def timed_out(code: int, output: str) -> bool:
    """A run cut by its timeout (engine.sandbox.core.process.run_process: exit -1, "Timed out after ...")."""
    return code == -1 and "Timed out" in (output or "")


def status_of_reason(why: str) -> str:
    """The status of a run that gave no verdict, from its reason."""
    return TIMEOUT if str(why or "").startswith(TIMEOUT_REASON) else NOT_RUN


def record(statuses: dict[str, str], name: str, status: str) -> None:
    """Merges one run's status into the tool's status (the most telling wins)."""
    current = statuses.get(name)
    if current is None or _RANK[status] > _RANK[current]:
        statuses[name] = status


__all__ = ["FINDINGS", "NOT_RUN", "PASSED", "TIMEOUT", "TIMEOUT_REASON", "record", "status_of_reason", "timed_out"]
