"""
business_competitors, the competitor-table tool of the "business" agent (agent.py adds it to the tools of
tools.py): the table and the report are built by competitors.py from the values the agent read, each with its
link or file name; the tool writes the report (.md) and the table (.csv, sources in the last rows) to the chat's
outputs folder under free names. It never fetches anything: the agent reads the pages with fetch_webpage first.
"""

from __future__ import annotations

from engine.domains.framework.domain_tool import finish
from engine.domains.professional.business import tools_schemas as defs
from engine.domains.professional.business.tools import _BusinessTool, _outputs, _write_csv
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.media.subtitles import unique_output


class BusinessCompetitorsTool(_BusinessTool):
    name = "business_competitors"
    description = defs.COMPETITORS_DESCRIPTION
    input_schema = defs.COMPETITORS_SCHEMA
    annotations = defs.NEW_FILES

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.professional.business import BusinessError, competitors

        try:
            table = competitors.competitive_table(
                arguments.get("subject"), arguments.get("competitors"), arguments.get("features"),
                arguments.get("cells"), include_carlegid_facts=bool(arguments.get("include_carlegid_facts")))
        except (BusinessError, ValueError, TypeError) as exc:
            return ToolResult.failure(f"business_competitors: {exc}")
        report = competitors.render_markdown(table)
        stem = str(arguments.get("name") or "competitors")[:80]
        markdown = unique_output(_outputs(context), stem, ".md")
        markdown.write_text(report, encoding="utf-8")
        table_file = unique_output(_outputs(context), stem, ".csv")
        source_rows = [[f"[{n}]", source] for n, source in enumerate(table.sources(), 1)]
        _write_csv(table_file, ["Feature", *table.entities],
                   table.rows(numbered=True) + ([["Sources"]] + source_rows if source_rows else []))
        return finish(context, f"business_competitors: written {markdown} and {table_file}\n\n{report}",
                      [markdown, table_file])

