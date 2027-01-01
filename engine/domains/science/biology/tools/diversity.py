"""The BioDiversityTool tool."""

from __future__ import annotations

import asyncio

from engine.domains.science.biology import BiologyError
from engine.domains.science.biology import tool_specs as specs
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.biology.tools.common import _PathTool, deliver


class BioDiversityTool(_PathTool):
    name = "bio_diversity"
    description = specs.DIVERSITY_DESCRIPTION
    input_schema = specs.DIVERSITY_SCHEMA
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.biology import diversity

        try:
            samples = arguments.get("samples") if isinstance(arguments.get("samples"), dict) else None
            if not samples:
                path = self._existing(arguments, context)
                group = str(arguments.get("group_by") or "")
                if path.suffix.lower() == ".zip":
                    samples = await asyncio.to_thread(diversity.from_dwca, path, group)
                else:
                    samples = diversity.from_table(path.read_text(encoding="utf-8-sig", errors="replace"), group)
            report = diversity.report(samples, arguments.get("rarefy_to"))
        except (BiologyError, TypeError, ValueError, OSError) as exc:
            return self.failure(exc)
        return deliver(report, context, "diversity", "CarlEgid's diversity indices (engine/biology/diversity.py)")
