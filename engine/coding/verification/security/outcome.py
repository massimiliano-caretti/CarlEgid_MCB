"""
Result of one security gate run: new secrets / SAST issues / vulnerabilities / licenses, card data, findings.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from engine.coding.verification.check_status import FINDINGS, NOT_RUN, PASSED, record, status_of_reason
from engine.coding.verification.security.common import MAX_ROWS
from engine.coding.verification.security.licenses import LicenseRow
from engine.coding.verification.security.sast import SastIssue
from engine.coding.verification.security.secret_scan import SecretHit
from engine.coding.verification.security.vulnerabilities import Vulnerability

# --------------------------------------------------------------------------- #
# Outcome
# --------------------------------------------------------------------------- #

@dataclass
class SecurityOutcome:
    secrets: list[SecretHit] = field(default_factory=list)        # NEW secrets of the turn (blocking unless allowed)
    secrets_pre_existing: int = 0
    sast: list[SastIssue] = field(default_factory=list)            # NEW issues
    sast_pre_existing: int = 0
    vulnerabilities: list[Vulnerability] = field(default_factory=list)
    licenses: list[LicenseRow] = field(default_factory=list)
    new_dependencies: list[str] = field(default_factory=list)
    checked: list[str] = field(default_factory=list)               # areas / tools that ran
    not_run: list[dict] = field(default_factory=list)              # {"what", "why"}
    duration_s: float = 0.0
    statuses: dict[str, str] = field(default_factory=dict)         # tool -> passed | findings | timeout | not_run
    missing: list[str] = field(default_factory=list)               # optional tools due here but not installed

    @property
    def blocking_secrets(self) -> list[SecretHit]:
        return [hit for hit in self.secrets if not hit.allowed]

    def note_not_run(self, what: str, why: str, tool: str = "") -> None:
        """A check without a verdict; with `tool`, also that tool's status (timeout or not run, from `why`)."""
        if not any(item["what"] == what for item in self.not_run):
            self.not_run.append({"what": what, "why": why})
        if tool:
            record(self.statuses, tool, status_of_reason(why))

    def note_missing(self, name: str) -> None:
        """An optional tool that is not installed: not run (card data only, never a pass)."""
        if name not in self.missing:
            self.missing.append(name)
        record(self.statuses, name, NOT_RUN)

    def mark(self, name: str, found: bool | None = None) -> None:
        """A tool / area that ran; `found` (when known) gives its status: findings or passed."""
        if name not in self.checked:
            self.checked.append(name)
        if found is not None:
            record(self.statuses, name, FINDINGS if found else PASSED)

    def to_dict(self) -> dict:
        return {"checked": list(self.checked), "secrets": [h.to_dict() for h in self.secrets[:MAX_ROWS]],
                "secrets_pre_existing": self.secrets_pre_existing,
                "sast": [i.to_dict() for i in self.sast[:MAX_ROWS]], "sast_pre_existing": self.sast_pre_existing,
                "dependencies": [v.to_dict() for v in self.vulnerabilities[:MAX_ROWS]],
                "licenses": [row.to_dict() for row in self.licenses[:MAX_ROWS]],
                "new_dependencies": list(self.new_dependencies[:MAX_ROWS]), "not_run": list(self.not_run),
                "duration_s": round(self.duration_s, 2), "statuses": dict(self.statuses), "missing": list(self.missing)}

    def findings(self) -> list:
        from engine.coding.verification import findings as F

        result = []
        blocking = self.blocking_secrets
        if blocking:
            lines: dict[str, list[int]] = {}
            for hit in blocking:
                lines.setdefault(hit.file, []).append(hit.line)
            result.append(F.secret_leak([h.text() for h in blocking], [h.file for h in blocking], lines))
        sast_block = [i for i in self.sast if i.blocking]
        sast_warn = [i for i in self.sast if not i.blocking]
        if sast_block:
            result.append(F.insecure_code([i.text() for i in sast_block], [i.file for i in sast_block], blocking=True))
        if sast_warn:
            result.append(F.insecure_code([i.text() for i in sast_warn], [i.file for i in sast_warn], blocking=False))
        vuln_block = [v for v in self.vulnerabilities if v.blocking]
        vuln_other = [v for v in self.vulnerabilities if not v.blocking]
        if vuln_block:
            result.append(F.vulnerable_dependency([v.text() for v in vuln_block], blocking=True))
        if vuln_other:
            result.append(F.vulnerable_dependency([v.text() for v in vuln_other], blocking=False))
        flagged = [row for row in self.licenses if row.verdict != "allowed"]
        if flagged:
            result.append(F.license_issue([row.text() for row in flagged], blocking=any(r.blocking for r in flagged)))
        return result
