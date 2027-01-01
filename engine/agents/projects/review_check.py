"""
The deterministic re-check of a project reviewer's findings (the reviewer role's `review_verdict` artefact), the same
code the coding team's independent reviewer goes through (engine/agents/review/finding_check.py): a high or medium
finding that cites a file that is not there, a line past the end of it, or code that is not in it is REFUTED; one
whose quoted code is at the cited place is CONFIRMED; the others stay undecided. No model is asked.

  recheck(result, root, diff)   the RoleResult with one evidence line per re-checked finding and a summary line;
                                a "done" with a high finding the code did not refute becomes "blocked" (the coding
                                team's rule, team_mode.confirmed_high). Nothing else is changed: a refuted finding
                                never turns a role's "blocked" into a "done" (only the role or the user does that).
"""

from __future__ import annotations

from pathlib import Path

from engine.agents.projects.handoff import Evidence, RoleResult

VERDICT = "review_verdict"
MAX_LINES = 12


def _findings(result: RoleResult) -> list:
    from engine.agents.review.findings import Finding

    art = result.artifact_json(VERDICT) or {}
    found = []
    for item in art.get("findings") or []:
        if not isinstance(item, dict):
            continue
        line = item.get("line")
        file = str(item.get("file") or "").strip()
        found.append(Finding(severity=str(item.get("severity") or "low").strip().lower(),
                             message=" ".join(str(item.get("message") or "").split())[:600],
                             evidence=f"{file}:{line}" if file and line else file, file=file,
                             line=line if isinstance(line, int) and not isinstance(line, bool) and line > 0 else None))
    return found


def recheck(result: RoleResult, root: Path | str | None, diff: str = "") -> RoleResult:
    from engine.agents.review.finding_check import deterministic_check
    from engine.agents.review.findings import BLOCKING, CONFIRMED, UNVERIFIED
    from engine.agents.specialists.team_mode import confirmed_high

    findings = _findings(result)
    if not findings:
        return result
    base = Path(root) if root else None
    refuted = 0
    lines: list[str] = []
    for finding in findings:
        if finding.severity not in BLOCKING:
            continue
        verdict, reason = deterministic_check(finding, base, None, diff)
        if verdict is None:
            continue
        finding.verification = CONFIRMED if verdict else UNVERIFIED
        refuted += not verdict
        lines.append(f"re-checked by code: [{finding.severity}] {finding.message[:200]} ({finding.evidence}): "
                     f"{'confirmed' if verdict else 'refuted'}, {reason}")
    high = confirmed_high(findings)
    result.evidence += [Evidence("note", line) for line in lines[:MAX_LINES]]
    result.evidence.append(Evidence("note", f"{len(findings)} finding(s): {len(high)} high not refuted, {refuted} "
                                            "refuted by code"))
    if high and result.status == "done":
        result.status = "blocked"
        result.blockers += [f"high finding not refuted by code: {finding.message[:200]}" for finding in high]
    return result
