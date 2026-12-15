"""The WritingNewsExportTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.arts.writing import tool_schemas as schemas
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.arts.writing.tools.common import _outputs


class WritingNewsExportTool(DomainTool):
    name = "writing_news_export"
    group = "files"
    annotations = ToolAnnotations(destructive_hint=False, open_world_hint=False)
    description = schemas.NEWS_EXPORT_DESCRIPTION
    input_schema = schemas.NEWS_EXPORT

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.writing.publishing import NewsStory, PublishingError, newsml_item, nitf_document

        fmt = str(arguments.get("format") or "nitf").lower()
        keywords = [str(k) for k in arguments.get("keywords") or [] if str(k).strip()]
        story = NewsStory(headline=str(arguments.get("headline") or ""), body=str(arguments.get("body") or ""),
                          subheadline=str(arguments.get("subheadline") or ""), byline=str(arguments.get("byline") or ""),
                          city=str(arguments.get("city") or ""), date=str(arguments.get("date") or ""),
                          abstract=str(arguments.get("abstract") or ""), keywords=keywords,
                          language=str(arguments.get("language") or "it"), slugline=str(arguments.get("slugline") or ""))
        if not story.headline.strip() or not story.body.strip():
            return ToolResult.failure("headline and body are required")
        try:
            content = nitf_document(story) if fmt == "nitf" else newsml_item(story)
        except PublishingError as exc:
            return ToolResult.failure(str(exc))
        output = _outputs(context, story.slugline or story.headline[:40], ".nitf.xml" if fmt == "nitf" else ".newsml.xml")
        try:
            output.write_text(content, encoding="utf-8")
        except OSError as exc:
            return ToolResult.failure(f"could not write {output.name}: {exc.strerror or exc}")
        return ToolResult(f"Written {output} ({fmt.upper()}).\n\n" + truncate(content, 3000), files=[output])
