"""
The security agent's main-loop tool (security.md `main_tools`, I217 M2 g): sec_audit, and the base class and helpers
every security tool shares (engine/domains/computing/security/tools.py imports them from here). Kept apart from the
agent's other tools so that creating the main-loop tool at startup imports this module and the probe only: the audit
checks are imported when an audit runs, the scanners, the OSV database and the network code with the agent's tools.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from engine.domains.computing.security.probe import Finding, Probe, sort_findings, summary
from engine.domains.framework import dependencies
from engine.domains.framework.domain_tool import DomainTool, finish, to_json
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView

GROUP = "security"
PROBE_FACTORY = Probe                                   # tests replace it (recorded outputs of every OS)
MAX_FINDINGS = 120


def _agent():
    from engine.domains.computing.security.agent import AGENT
    return AGENT


def settings_of(services: SettingsView):
    from engine.core.settings import SecurityAgentSettings
    return getattr(services.settings, "security_agent", None) or SecurityAgentSettings()


def _require(context: ToolContext, *keys: str) -> str:
    services: SettingsView = context.services
    return dependencies.require(_agent(), list(keys), services.settings)


def _finish(context: ToolContext, data: Any, files: list[Path] | None = None) -> ToolResult:
    return finish(context, data if isinstance(data, str) else to_json(data), files)


def _findings_payload(findings: list[Finding], **extra) -> dict:
    ordered = sort_findings(findings)
    return {**extra, "summary": summary(findings),
            "findings": [f.to_dict() for f in ordered[:MAX_FINDINGS]],
            **({"omitted": len(ordered) - MAX_FINDINGS} if len(ordered) > MAX_FINDINGS else {}),
            "note": "Every finding comes from the command / file named in 'source'. Fixes are NOT applied: propose "
                    "them; a fix runs only through the sysadmin agent's confirmed fix tool or by the user."}


class _SecTool(DomainTool):
    group = GROUP
    owner_only = True
    read_only = False

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = str(arguments.get("action") or "")
        try:
            return await self.act(action, arguments, context)
        except (ValueError, TypeError, KeyError, FileNotFoundError, OSError) as exc:
            return ToolResult.failure(f"{self.name} {action}: {exc}".replace("  ", " "))

    async def act(self, action: str, a: dict, context: ToolContext) -> ToolResult:   # pragma: no cover
        raise NotImplementedError


# --------------------------------------------------------------------------- #
# Audit of this computer (the model-facing definitions: tool_schemas.py re-exports them)
# --------------------------------------------------------------------------- #

AUDIT_DESCRIPTION = (
    "Security audit of THIS computer, read-only, from the system's own commands: ports (listening + process), "
    "firewall, updates, remote (SSH / remote desktop), encryption (LUKS / BitLocker / FileVault), admins, startup. "
    "Findings with evidence and source; problems also get risk, fix and how to verify (proposed, not applied).")
AUDIT_SCHEMA = {"type": "object", "properties": {
    "checks": {"type": "array", "items": {"type": "string"}, "description": "Checks (unknown ignored; omitted: all)"}},
    "required": []}
AUDIT_ANNOTATIONS = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)


class SecAuditTool(_SecTool):
    name = "sec_audit"
    read_only = True
    description = AUDIT_DESCRIPTION
    input_schema = AUDIT_SCHEMA
    annotations = AUDIT_ANNOTATIONS

    async def act(self, action, a, context):
        from engine.domains.computing.security import audit

        wanted = [c for c in (a.get("checks") or []) if c in audit.CHECKS] or list(audit.CHECKS)
        probe = PROBE_FACTORY()
        await context.status(f"Security audit: {', '.join(wanted)}")
        findings = await asyncio.to_thread(audit.run_audit, probe, wanted)
        return _finish(context, _findings_payload(findings, os=probe.os_name, checks=wanted))
