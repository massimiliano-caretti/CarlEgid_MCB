"""The BioFlowTool tool."""

from __future__ import annotations

import asyncio

from engine.domains.science.biology import BiologyError
from engine.domains.science.biology import tool_specs as specs
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.biology.tools.common import _PathTool, _free, _stem, deliver


# --------------------------------------------------------------------------- #
# Lab files and models
# --------------------------------------------------------------------------- #

class BioFlowTool(_PathTool):
    name = "bio_flow_cytometry"
    description = specs.FLOW_DESCRIPTION
    input_schema = specs.FLOW_SCHEMA
    operation_key = "action"
    operations = specs.FLOW_SPECS
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.biology import fcs

        try:
            path = self._existing(arguments, context)
            data = await asyncio.to_thread(fcs.read_fcs, path)          # up to millions of events
            if arguments.get("compensate"):
                data = fcs.compensate(data)
            if arguments.get("action") == "gate":
                report, mask = fcs.apply_gates(data, list(arguments.get("gates") or []))
                files = []
                if arguments.get("export") and mask.any():
                    target = _free(context.workspace / "outputs", _stem(path.stem + "_gated", "gated"), ".fcs")
                    fcs.write_fcs(target, data.names, data.data[mask], data.labels,
                                  {"$SRC": path.name, "CARLEGID_GATES": "; ".join(r["gate"] for r in report.rows)})
                    files.append(target)
                    report.lines.append(f"Exported {int(mask.sum())} events: {target}")
                result = deliver(report, context, path.stem + "_gates", "CarlEgid's FCS reader (engine/biology/fcs.py)")
                result.files = files + result.files
                return result
            report = fcs.describe(data)
        except (BiologyError, TypeError, ValueError, OSError) as exc:
            return self.failure(exc)
        return deliver(report, context, path.stem, "CarlEgid's FCS reader (engine/biology/fcs.py)")
