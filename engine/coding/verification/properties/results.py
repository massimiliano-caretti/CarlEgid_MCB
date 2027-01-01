"""
The results of the property checks (LAB-3) in the shapes the review layer already reads.

PropertyCheck has the protocol of intent_checks.CommandCheck (status passed | failed | not_run, reason, blocking,
row(), finding(), fix_line(), report_line(), to_dict()), so the review coordinator handles both alike: a failed check
is a finding sent back to the model in the shared fix rounds, each one a requirement-like row of the verification card
(kind "property"), a not-run one a "skipped" row and a line of the correction block (never "passed").

  annotate_evidence(evidence, checks)  TurnEvidence: property_failures (a "fixed" / "verified" / "done" claim is then
                                       contradicted, claims.py), red_green rows "property: ..." for a property that
                                       failed on the original code and holds now (the red/green proof)
  request_results(loop)                the checks of the turn as request_checks.CheckResult-like rows: a requirement of
                                       the checklist that speaks of a failed property is unmet, with what ran as
                                       evidence (engine/agents/modes/requirements_check.py)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from engine.core.i18n import localization_fields, msg

PASSED, FAILED, NOT_RUN = "passed", "failed", "not_run"       # the values of intent_checks
CATEGORY = "property_check"
STATE_ATTRIBUTE = "property_checks"
PROPERTY_PREFIX = "property: "
FIX_DETAIL_CHARS = 500


def _short(text: Any, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def not_checked_reason(code: str, function: str = "", error: str = "", seconds: int = 0) -> Any:
    """The translated text of a reason code (targets.py, run.py, probe_script.py)."""
    texts = {
        "no_function": msg("Not checked: no changed Python function it applies to"),
        "ambiguous": msg("Not checked: several changed functions, the requirement names none of them"),
        "no_partner": msg("Not checked: no inverse function of {function} was found", function=function),
        "not_python": msg("Not checked: property checks run on Python code only"),
        "no_inputs": msg("Not checked: no input of {function} could be generated", function=function),
        "all_raised": msg("Not checked: {function} raised on every generated input ({error})", function=function,
                          error=_short(error, 120)),
        "not_applicable": msg("Not checked: the results of {function} hold nothing it speaks of", function=function),
        "load_error": msg("Not checked: {function} could not be loaded ({error})", function=function,
                          error=_short(error, 120)),
        "no_sandbox": msg("Not checked: no sandbox isolation on this computer"),
        "timeout": msg("Not checked: the check did not finish within {seconds} s", seconds=seconds),
        "turn_time": msg("Not checked: no time left in this turn"),
        "budget": msg("Not checked: the check did not finish within {seconds} s", seconds=seconds),
    }
    return texts.get(code) or msg("Not checked: the check could not run ({error})", error=_short(error or code, 160))


@dataclass
class PropertyCheck:
    requirement: str                       # the sentence, in the user's words
    kind: str
    function: str = ""                     # module.function it ran on ("" = none)
    status: str = NOT_RUN
    reason: Any = ""                       # msg() text
    blocking: bool = False
    examples: int = 0
    counterexample: str = ""
    detail: str = ""                       # English: what came back and why it breaks the requirement
    before: str = ""                       # the same check on the ORIGINAL code: pass | fail | not_checked | absent
    seconds: float = 0.0
    source: str = "request"
    params: dict = field(default_factory=dict)
    category: str = CATEGORY

    @property
    def proven(self) -> bool:
        """Red on the code before the turn, green now: the change made the requirement hold."""
        return self.status == PASSED and self.before == "fail"

    def title(self) -> Any:
        return msg("Property check: {requirement}", requirement=_short(self.requirement, 160))

    def row(self, row_id: int) -> dict:
        status = {PASSED: "met", FAILED: "unmet"}.get(self.status, "unchecked")
        evidence = {"text": str(self.reason), **localization_fields(self.reason)} if self.reason else None
        return {"id": row_id, "text": str(self.title()), **localization_fields(self.title()), "kind": "property",
                "status": status, "evidence": evidence, "method": "property", "function": self.function,
                "property": self.kind}

    def finding(self):
        if self.status != FAILED:
            return None
        from engine.agents.review.findings import Finding

        return Finding(severity="high" if self.blocking else "low", message=str(self.reason)[:600],
                       evidence=_short(self.function or self.requirement, 200), category=CATEGORY,
                       source="verification", key=getattr(self.reason, "key", ""),
                       params=dict(getattr(self.reason, "params", {}) or {}))

    def fix_line(self) -> str:
        """The broken requirement for the model (English), with the counterexample that ran (blocking ones only reach
        the model: the coordinator's fix_lines)."""
        return (f"The requirement \"{_short(self.requirement, 200)}\" does not hold when {self.function} runs: input "
                f"{self.counterexample} -> {_short(self.detail, FIX_DETAIL_CHARS)}. This was run, not judged: fix the "
                f"code so it holds for every input of this kind, then run the tests again.")

    def report_line(self) -> Any:
        return self.reason

    def to_dict(self) -> dict:
        return {"requirement": self.requirement, "kind": self.kind, "function": self.function, "status": self.status,
                "reason": str(self.reason), "blocking": self.blocking, "examples": self.examples,
                "counterexample": self.counterexample, "detail": self.detail, "before": self.before,
                "seconds": round(self.seconds, 3), "source": self.source}


@dataclass
class ChecksState:
    key: tuple = ()
    checks: list = field(default_factory=list)


def checks_of(loop) -> list[PropertyCheck]:
    state = getattr(loop, STATE_ATTRIBUTE, None)
    return list(state.checks) if isinstance(state, ChecksState) else []


def _label(check: PropertyCheck) -> str:
    return f"{PROPERTY_PREFIX}{_short(check.requirement, 120)} ({check.function})"


def annotate_evidence(evidence, checks: list) -> None:
    """TurnEvidence: property_failures (the blocking ones: a function the sentence names, or the only one changed) and
    red_green "property: ..." rows (both replaced at every call)."""
    if evidence is None:
        return
    mine = [check for check in checks if getattr(check, "category", "") == CATEGORY]
    failures = [f"{_short(c.requirement, 120)} ({c.function}): {_short(c.detail, 160)}" for c in mine
                if c.status == FAILED and c.blocking]
    try:
        evidence.property_failures = failures
        rows = [row for row in getattr(evidence, "red_green", None) or []
                if not str(row.get("test", "")).startswith(PROPERTY_PREFIX)]
        evidence.red_green = rows + [{"test": _label(c), "status": "proven"} for c in mine if c.proven]
    except AttributeError:
        pass


# --------------------------------------------------------------------------- #
# The requirements checklist (request_checks.CheckResult-like rows)
# --------------------------------------------------------------------------- #

_WORD = re.compile(r"\w{3,}")


@dataclass(frozen=True)
class _Mention:
    sentence: str

    def mentioned_in(self, text: str) -> bool:
        """The requirement item speaks of this sentence: most of the shorter one's words are in the other."""
        mine, theirs = set(_WORD.findall(self.sentence.lower())), set(_WORD.findall((text or "").lower()))
        if not mine or not theirs:
            return False
        return len(mine & theirs) / min(len(mine), len(theirs)) >= 0.6


@dataclass
class RequirementResult:
    check: _Mention
    ok: bool | None
    evidence: str
    finding: str = ""


def request_results(loop) -> list[RequirementResult]:
    rows = []
    for check in checks_of(loop):
        if check.status == NOT_RUN or (check.status == FAILED and not check.blocking):
            continue                                  # not run, or run on a function the sentence may not mean
        ok = check.status == PASSED
        evidence = (f"property check run on {check.function}: held on {check.examples} generated inputs" if ok else
                    f"property check run on {check.function}: input {check.counterexample} -> "
                    f"{_short(check.detail, 200)}")
        rows.append(RequirementResult(_Mention(check.requirement), ok, evidence, "" if ok else evidence))
    return rows


__all__ = ["CATEGORY", "ChecksState", "FAILED", "NOT_RUN", "PASSED", "PropertyCheck", "RequirementResult",
           "annotate_evidence", "checks_of", "not_checked_reason", "request_results"]
