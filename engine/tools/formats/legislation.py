"""
Legislation XML (Akoma Ntoso, NIR / Normattiva): the legislation tool and the inspect_file / summarize_document view.

  legislation   read-only: the readable view of an act (header with the FRBR work / version and the events, then
                every article, paragraph and point with its references), ONE article (article=N), or the
                article-level comparison of two versions of the same law (compare_with: the other file; the two are
                put in date order); it writes nothing

Offered only by keyword (engine/agents/tool_choice/tool_selector/), like the other format tools.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, resolve_target, truncate
from engine.core.service_views import SettingsView

LEGAL_NOTE = "Technical reading of the text, not legal advice."


def _limit(context: ToolContext) -> int:
    services: SettingsView = context.services
    return int(getattr(services.settings.agent, "max_tool_output_chars", 20000) or 20000)


async def inspect_legislation(path: Path, context: ToolContext, article: str = "") -> ToolResult:
    """The readable view of an Akoma Ntoso / NIR file (inspect_file, summarize_document, the legislation tool)."""
    from engine.formats.legislation import LegislationError, read_legislation, render_view

    try:
        document = await asyncio.to_thread(read_legislation, path)
    except (LegislationError, OSError, ValueError) as exc:
        return ToolResult.failure(f"legislation file not read: {exc}")
    view = render_view(document, article=article, max_chars=max(2000, _limit(context) - 200))
    return ToolResult(truncate(f"Legislation file {path.name}\n{view}\n{LEGAL_NOTE}", _limit(context)))


class LegislationTool(Tool):
    name = "legislation"
    group = "documents"
    read_only = True
    path_scope = PATH_SCOPE_READ
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path", "compare_with")
    description = (
        "Reads a law in Akoma Ntoso or Normattiva (NIR) XML, read-only: title, versions and events, every "
        "article with paragraphs, points, references. article = one article only (e.g. \"2-bis\"). "
        "compare_with = another version of the same law: the article-level differences (changed, added, removed, "
        "repealed, renumbered, with the changed words). Technical reading, not legal advice: say so."
    )
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "The .xml / .akn file of the law"},
            "article": {"type": "string", "description": "Only this article (number, e.g. 5 or 2-bis)"},
            "compare_with": {"type": "string", "description": "Another version of the same law to compare with"},
        },
        "required": ["path"],
    }

    def permission_summary(self, arguments: dict) -> str:
        if arguments.get("compare_with"):
            return msg("Compare the versions {old} and {new} of a law", old=arguments.get("path", ""),
                       new=arguments.get("compare_with", ""))
        return msg("Read the law {path}", path=arguments.get("path", ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.legislation import (LegislationError, compare_versions, is_legislation_file, read_legislation,
                                        render_comparison)

        base = context.code_root
        path = resolve_target(str(arguments.get("path") or ""), base)
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        if not is_legislation_file(path):
            return ToolResult.failure(f"{path.name} is not Akoma Ntoso or NIR (Normattiva) XML")
        other_raw = str(arguments.get("compare_with") or "").strip()
        if not other_raw:
            await context.status(msg("Reading the law {name}", name=path.name))
            return await inspect_legislation(path, context, str(arguments.get("article") or "").strip())
        other = resolve_target(other_raw, base)
        if not other.is_file() or not is_legislation_file(other):
            return ToolResult.failure(f"{other.name} is not an Akoma Ntoso or NIR (Normattiva) XML file")
        await context.status(msg("Comparing the versions of {name}", name=path.name))
        try:
            first, second = await asyncio.gather(asyncio.to_thread(read_legislation, path),
                                                 asyncio.to_thread(read_legislation, other))
        except (LegislationError, OSError, ValueError) as exc:
            return ToolResult.failure(f"legislation file not read: {exc}")
        report = render_comparison(compare_versions(first, second))
        return ToolResult(truncate(f"{report}\n{LEGAL_NOTE}", _limit(context)))
