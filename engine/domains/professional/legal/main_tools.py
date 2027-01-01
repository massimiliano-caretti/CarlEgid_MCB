"""
The legal agent's main-loop tool (legal.md `main_tools`, I217 M2 g): legal_deadline, and the base class and helpers
every legal tool shares (engine/domains/professional/legal/tools.py imports them from here). Kept apart so that
creating the main-loop tool at startup imports this module and the schemas only, not the sources, contracts,
letters and employment tools; the deadline arithmetic loads when it runs.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.domain_tool import DomainTool, finish
from engine.domains.professional.legal import NOTICE
from engine.domains.professional.legal import tools_schemas as defs
from engine.tools.framework.base import ToolContext, ToolResult
from engine.core.service_views import SettingsView


def _agent():
    from engine.domains.professional.legal.agent import AGENT
    return AGENT


def _finish(context: ToolContext, text: str, files: list[Path] | None = None) -> ToolResult:
    services: SettingsView = context.services
    limit = int(getattr(services.settings.agent, "max_tool_output_chars", 20000) or 20000)
    return finish(context, f"{text}\n\n{NOTICE}", files, limit=limit)


class _LegalTool(DomainTool):
    group = "documents"
    owner_only = True
    read_only = True


# --------------------------------------------------------------------------- #
# Deadlines
# --------------------------------------------------------------------------- #

class LegalDeadlineTool(_LegalTool):
    name = "legal_deadline"
    description = defs.DEADLINE_DESCRIPTION
    input_schema = defs.DEADLINE_SCHEMA
    annotations = defs.OFFLINE_COMPUTE

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.professional.legal.deadlines import compute_deadline, render

        try:
            deadline = compute_deadline(
                arguments.get("start"), arguments.get("amount") or 0, str(arguments.get("unit") or "days"),
                str(arguments.get("kind") or "procedural"), str(arguments.get("direction") or "after"),
                august_suspension=arguments.get("august_suspension"), free=bool(arguments.get("free")),
                matter=str(arguments.get("matter") or ""), extra_holidays=arguments.get("extra_holidays") or ())
        except (ValueError, TypeError) as exc:
            return ToolResult.failure(f"legal_deadline: {exc}")
        return _finish(context, render(deadline))
