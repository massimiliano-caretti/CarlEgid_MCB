"""The BioDataFileTool tool."""

from __future__ import annotations


from engine.domains.science.biology import BiologyError
from engine.domains.science.biology import tool_specs as specs
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.biology.tools.common import _PathTool, deliver


class BioDataFileTool(_PathTool):
    name = "bio_read_data"
    description = specs.READ_DATA_DESCRIPTION
    input_schema = specs.READ_DATA_SCHEMA
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.biology import fieldfiles

        try:
            path = self._existing(arguments, context)
            suffix = path.suffix.lower()
            if suffix == ".cnv":
                report = fieldfiles.describe_cnv(path)
            elif suffix == ".rdml":
                report = fieldfiles.read_rdml(path)
                from engine.domains.science.biology.numeric import Series
                report.series = report.series or [Series("Cq", list(range(len(report.rows))),
                                                         [r["cq"] if r["cq"] != "" else float("nan")
                                                          for r in report.rows], points=True)]
                report.x_label, report.y_label, report.title = "reaction", "Cq", "qPCR Cq values"
            else:
                return ToolResult.failure("bio_read_data reads .cnv (Sea-Bird CTD) and .rdml (qPCR) files; other "
                                          "formats: inspect_file / read_file")
        except (BiologyError, OSError, ValueError) as exc:
            return self.failure(exc)
        return deliver(report, context, path.stem, "CarlEgid's field-file readers (engine/biology/fieldfiles.py)")
