"""The PsychReferenceTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import to_json
from engine.domains.humanities.psychology.tool_schemas import (
    OFFLINE_READ, REFERENCE_DESCRIPTION,
    REFERENCE_OPERATIONS, REFERENCE_SCHEMA)

from engine.domains.humanities.psychology.tools.common import _PsychTool, _finish, psychology_settings
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Reference (no patient data)
# --------------------------------------------------------------------------- #

class PsychReferenceTool(_PsychTool):
    name = "psych_reference"
    read_only = True
    patient_data = False
    description = REFERENCE_DESCRIPTION
    input_schema = REFERENCE_SCHEMA
    operations = REFERENCE_OPERATIONS
    operation_key = "action"
    annotations = OFFLINE_READ

    def redact_arguments(self, arguments: dict, context: ToolContext) -> dict | None:
        return None                    # nothing personal in a reference call

    def audit_summary(self, result: ToolResult) -> str:
        return result.output

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.psychology import criteria, scales, training

        action = str(arguments.get("action") or "")
        try:
            if action == "scales":
                return _finish(context, to_json(scales.catalogue()), note=False)
            if action == "items":
                return _finish(context, to_json(scales.items(str(arguments.get("scale") or ""))), note=False)
            if action == "icd11":
                release, source = None, "built-in subset of common chapter 06 categories"
                services: SettingsView = context.services
                path = psychology_settings(services.settings).icd11_release
                if path:
                    release = await asyncio.to_thread(criteria.read_release, Path(path).expanduser())
                    source = f"WHO release file {Path(path).name}"
                found = criteria.lookup(str(arguments.get("query") or ""), release)
                return _finish(context, to_json({"source": source, "licence": "ICD-11, WHO, CC BY-ND 3.0 IGO",
                                               "browser": criteria.ICD11_BROWSER, "categories": found}), note=False)
            if action == "training_cases":
                return _finish(context, to_json(training.cases()) + "\nAll cases are fictional.", note=False)
            if action == "training_case":
                return _finish(context, to_json(training.case(str(arguments.get("training_case") or ""),
                                                            bool(arguments.get("reveal")))), note=False)
            if action == "training_evaluate":
                return _finish(context, to_json(training.evaluate(str(arguments.get("training_case") or ""),
                                                                list(arguments.get("proposals") or []))))
        except (ValueError, OSError) as exc:
            return ToolResult.failure(str(exc))
        return ToolResult.failure(f"unknown action {action!r}")
