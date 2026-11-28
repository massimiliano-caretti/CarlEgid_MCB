"""The security audit of this computer: the checks and run_audit()."""

from __future__ import annotations

from typing import Callable

from engine.domains.computing.security.probe import UNKNOWN, Finding, Probe

from engine.domains.computing.security.audit.ports import check_ports
from engine.domains.computing.security.audit.accounts import check_admins, check_startup
from engine.domains.computing.security.audit.encryption import check_encryption
from engine.domains.computing.security.audit.firewall import check_firewall
from engine.domains.computing.security.audit.remote import check_remote
from engine.domains.computing.security.audit.updates import check_updates

CHECKS = ("ports", "firewall", "updates", "remote", "encryption", "admins", "startup")


RUNNERS: dict[str, Callable[[Probe], list[Finding]]] = {
    "ports": check_ports, "firewall": check_firewall, "updates": check_updates, "remote": check_remote,
    "encryption": check_encryption, "admins": check_admins, "startup": check_startup,
}


def run_audit(probe: Probe, checks: list[str] | None = None) -> list[Finding]:
    """The chosen checks (all by default); a check that fails is reported as unknown, never hides the others."""
    findings: list[Finding] = []
    for name in checks or list(CHECKS):
        runner = RUNNERS.get(name)
        if runner is None:
            continue
        try:
            findings += runner(probe)
        except Exception as exc:                          # one broken reader never hides the other checks
            findings.append(Finding(name, f"Check '{name}' failed", UNKNOWN, f"{type(exc).__name__}: {exc}"[:300]))
    return findings
