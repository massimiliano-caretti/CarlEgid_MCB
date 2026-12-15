"""The WritingOnixTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.arts.writing import tool_schemas as schemas
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.arts.writing.tools.common import _outputs


class WritingOnixTool(DomainTool):
    name = "writing_onix"
    group = "files"
    annotations = ToolAnnotations(destructive_hint=False, open_world_hint=False)
    description = schemas.ONIX_DESCRIPTION
    input_schema = schemas.ONIX

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.writing.publishing import OnixProduct, PublishingError, onix_message

        contributors = []
        for item in arguments.get("contributors") or []:
            if isinstance(item, (list, tuple)) and item:
                contributors.append((str(item[0]), str(item[1]) if len(item) > 1 else "author"))
        try:
            product = OnixProduct(
                title=str(arguments.get("title") or ""), isbn=str(arguments.get("isbn") or ""),
                contributors=contributors, subtitle=str(arguments.get("subtitle") or ""),
                form=str(arguments.get("form") or "paperback"), language=str(arguments.get("language") or "it"),
                pages=int(arguments.get("pages") or 0), subjects=[str(s) for s in arguments.get("subjects") or []],
                description=str(arguments.get("description") or ""), publisher=str(arguments.get("publisher") or ""),
                publication_date=str(arguments.get("publication_date") or ""),
                price=float(arguments["price"]) if arguments.get("price") is not None else None,
                currency=str(arguments.get("currency") or "EUR"),
                countries=[str(c) for c in arguments.get("countries") or ["IT"]])
            content = onix_message(product)
        except (PublishingError, ValueError, TypeError) as exc:
            return ToolResult.failure(str(exc))
        output = _outputs(context, f"onix_{product.title[:40]}", ".xml")
        try:
            output.write_text(content, encoding="utf-8")
        except OSError as exc:
            return ToolResult.failure(f"could not write {output.name}: {exc.strerror or exc}")
        return ToolResult(f"Written {output} (ONIX 3.0).\n\n" + truncate(content, 3000), files=[output])
