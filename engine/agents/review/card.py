"""
Data of the verification card shown at the end of a coding turn (interface/js/components/verification_card.js).

Shape (attachment of kind "verification", stored with the last answer of the turn):
{
  "id", "kind": "verification", "name": "verification",
  "level": "off|light|standard|thorough",
  "status": "ok" | "partial" | "issues" | "unverified",   (partial: nothing failed, some checks were skipped)
  "rounds": fix rounds used, "max_rounds": limit,
  "tests": {"runs": n, "ran": bool, "after_last_change": bool, "ok": bool|None,
            "passed": n, "failed": n, "failing": [ids], "pre_existing": [ids], "regressions": [ids],
            "impact": status, "full_suite": status},
  "red_green": [{"test", "status": "proven|ineffective"}], "flaky": [ids], "uncovered": ["file:lines"],
  "findings": [{"severity", "message", "evidence", "file", "line", "snippet", "category", "source", "sent_to_fix"}],
  "problems": [text]            (diagnostics / tests reported by the automatic verification),
  "corrections": [{"sentence", "status", "text", "key", "params"}],
  "todos_unfinished": [{"id", "text", "status"}],
  "skipped": [{"text", "key", "params"}],
  "static": {"checked": [tool], "files", "problems": [{"tool", "file", "line", "code", "message", "severity"}],
             "errors", "warnings", "pre_existing", "skipped", "duration_s"} | None   (NEW problems only),
  "app": {"kind", "command", "url", "started", "ok", "blank", "title", "exceptions", "console_errors",
          "failed_requests", "not_run", "failure", "error", "duration_s", "screenshot": file info | None} | None,
  "security": {"checked", "secrets": [{"rule", "description", "file", "line", "masked", "source", "allowed"}],
               "secrets_pre_existing", "sast": [{"tool", "rule", "file", "line", "severity", "message", "advice",
               "snippet", "blocking"}], "sast_pre_existing", "dependencies": [{"package", "version", "ecosystem", "id",
               "severity", "tool", "summary", "fix", "new", "blocking"}], "licenses": [{"package", "version",
               "ecosystem", "license", "verdict", "source", "blocking"}], "new_dependencies", "not_run": [{"what", "why"}],
               "duration_s"} | None   (deterministic security gate: engine/coding/verification/security_gate.py),
  "mutation": {"score", "total", "killed", "survived", "timeouts", "generated", "skipped",
               "surviving": [{"file", "line", "operator", "mutation", "status"}], "tests", "not_run", "duration_s"} | None
               (engine/coding/verification/mutation/),
  "review": {"ran": bool, "model": name, "seconds": s, "summary": text},
  "requirements": [{"id", "text", "kind", "status": "met|unmet|unchecked", "evidence": {"text", "key", "params"}|None,
                    "method": "diff|tests|model|"}]   (engine/agents/modes/requirements.py)
}
Every user-facing text is a msg() text: the card translates it with its key and params.
Deterministic results (tests, static checks, security gate, mutation testing, findings with source "verification")
are shown in the card's "Deterministic checks" part; the model's judgement (reviewer findings) under "Review".
"""

from __future__ import annotations

from typing import Any

from engine.agents.review.claims import ClaimReport
from engine.agents.review.evidence_port import TurnEvidence
from engine.agents.review.findings import Finding
from engine.core.i18n import localization_fields
from engine.core.ids import new_id


def localized(text: Any) -> dict:
    return {"text": str(text), **localization_fields(text)}


def build_card(*, level: str, evidence: TurnEvidence, findings: list[Finding] | None = None,
               sent_to_fix: set[int] | None = None, problems: list[str] | None = None,
               claims: ClaimReport | None = None, todos_unfinished: list[dict] | None = None,
               skipped: list[Any] | None = None, rounds: int = 0, max_rounds: int = 0,
               review: dict | None = None, requirements: list[dict] | None = None) -> dict:
    findings = findings or []
    sent_to_fix = sent_to_fix or set()
    last = evidence.last_run
    tests = {
        "runs": len(evidence.test_runs), "ran": evidence.tests_run, "after_last_change": evidence.tests_after_last_change,
        "ok": None if last is None else last.ok, "passed": last.passed if last else 0,
        "failed": last.failures if last else 0, "failing": list(last.failing) if last else [],
        "pre_existing": list(evidence.baseline_failures), "regressions": list(evidence.regressions),
        "impact": evidence.impact_status, "full_suite": evidence.full_suite_status or derived_full_suite_status(evidence),
        "available": evidence.tests_available,
        "selection": [{"test": test, "reason": reason}
                      for test, reason in list((getattr(evidence, "test_selection", None) or {}).items())[:12]],
    }
    corrections = [{"sentence": c.sentence, "status": c.status, **c.note} for c in (claims.corrections if claims else [])]
    finding_rows = [{**f.to_dict(), "sent_to_fix": index in sent_to_fix} for index, f in enumerate(findings)]
    skipped_rows = [dict(item) for item in getattr(evidence, "check_crashes", None) or []]     # a check crashed
    skipped_rows += [item if isinstance(item, dict) else localized(item) for item in (skipped or [])]
    skipped_rows += [item if isinstance(item, dict) else localized(item) for item in evidence.skipped]
    seen: set[str] = set()
    skipped_rows = [row for row in skipped_rows if not (row.get("text") in seen or seen.add(row.get("text")))]
    open_problem = (any(f.blocking and i not in sent_to_fix for i, f in enumerate(findings))
                    or (last is not None and not last.ok) or bool(evidence.regressions) or bool(corrections))
    requirements = list(requirements or [])
    unmet_requirements = any(row.get("status") == "unmet" for row in requirements)
    if open_problem or problems or todos_unfinished or unmet_requirements:
        status = "issues"
    elif not evidence.verified_after_last_change or getattr(evidence, "check_crashes", None):
        status = "unverified"
    elif partially_verified(tests, skipped_rows, requirements, level):
        status = "partial"
    else:
        status = "ok"
    return {
        "id": new_id(), "kind": "verification", "name": "verification", "level": level, "status": status,
        "rounds": rounds, "max_rounds": max_rounds, "tests": tests,
        "red_green": list(evidence.red_green), "flaky": list(evidence.flaky), "uncovered": list(evidence.uncovered),
        "findings": finding_rows, "problems": [str(p)[:600] for p in problems or []][:8],
        "corrections": corrections, "todos_unfinished": list(todos_unfinished or []),
        "skipped": skipped_rows, "review": review or {"ran": False}, "requirements": requirements,
        "static": evidence.static or None, "app": evidence.app or None,
        "security": getattr(evidence, "security", None) or None, "mutation": getattr(evidence, "mutation", None) or None,
    }


def partially_verified(tests: dict, skipped_rows: list[dict], requirements: list[dict], level: str) -> bool:
    """
    Nothing failed, but not everything was checked: a step was skipped, a requirement stayed unchecked, or only
    the related tests ran while the level expects the full suite ("standard" and above).
    """
    if skipped_rows:
        return True
    if any(row.get("status") not in ("met",) for row in requirements):
        return True
    full_suite = tests.get("full_suite") or ""
    return bool(tests.get("ok")) and level in ("standard", "thorough") and full_suite in ("", "not_run")


def derived_full_suite_status(evidence: TurnEvidence) -> str:
    """Full-suite status from the runs of the loop when the verification package gave none:
    passed / failed (the whole suite ran after the last change), not_run (only targeted runs), "" (no run)."""
    fresh = [r for r in evidence.test_runs if r.after_last_edit]
    if not fresh:
        return ""
    full = [r for r in fresh if r.full_suite is not False]
    if not full:
        return "not_run"
    return "passed" if full[-1].ok else "failed"


def card_worth_showing(card: dict) -> bool:
    """A card for turns where something was checked, found or skipped (not for plain answers)."""
    tests = card["tests"]
    return bool(tests["runs"] or card["findings"] or card["problems"] or card["corrections"] or card["todos_unfinished"]
                or card["skipped"] or card["review"].get("ran") or card["rounds"] or card.get("app")
                or (card.get("static") or {}).get("problems")
                or _security_worth_showing(card.get("security")) or (card.get("mutation") or {}).get("total")
                or any(row.get("status") == "unmet" for row in card.get("requirements") or []))


def _security_worth_showing(data: dict | None) -> bool:
    if not data:
        return False
    return bool(data.get("secrets") or data.get("sast") or data.get("dependencies")
                or any(row.get("verdict") != "allowed" for row in data.get("licenses") or []))
