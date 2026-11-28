"""The WritingEpubTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.arts.writing import tool_schemas as schemas
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.arts.writing.tools.common import _manuscript, _outputs, _path, _require


class WritingEpubTool(DomainTool):
    name = "writing_epub"
    group = "files"
    path_scope = "file_read"
    path_arguments = ("path", "cover")
    annotations = ToolAnnotations(destructive_hint=False, open_world_hint=False)
    description = schemas.EPUB_DESCRIPTION
    input_schema = schemas.EPUB

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.common.safety import FormatUnavailable, UnsafeDocument
        from engine.domains.arts.writing.manuscripts import ManuscriptError
        from engine.domains.arts.writing.publishing import BookMeta, PublishingError, build_epub, check_epub_structure

        try:
            manuscript = await asyncio.to_thread(_manuscript, {"path": arguments.get("path")}, context)
            meta = BookMeta(title=str(arguments.get("title") or manuscript.title), author=str(arguments.get("author") or ""),
                            language=str(arguments.get("language") or "it"), isbn=str(arguments.get("isbn") or ""),
                            publisher=str(arguments.get("publisher") or ""), date=str(arguments.get("date") or ""),
                            description=str(arguments.get("description") or ""),
                            rights=str(arguments.get("rights") or ""))
            cover = _path(arguments, context, "cover")
            if cover is not None and not cover.is_file():
                return ToolResult.failure(f"cover not found: {cover}")
            output = _outputs(context, manuscript.title or "book", ".epub")
            await asyncio.to_thread(build_epub, manuscript.chapters, meta, output, cover)
            problems = await asyncio.to_thread(check_epub_structure, output)
        except (ManuscriptError, PublishingError, FormatUnavailable, UnsafeDocument, ValueError, OSError) as exc:
            return ToolResult.failure(str(exc))
        lines = [f"Written {output} ({len(manuscript.chapters)} chapters).",
                 "Structure check: " + ("OK" if not problems else "; ".join(problems))]
        lines.append(await epubcheck_report(output, context))
        return ToolResult("\n".join(lines), files=[output])


def find_epubcheck() -> list[str]:
    """The epubcheck command (the packaged program, or epubcheck.jar unpacked under ~/.local/opt run with Java)."""
    import os

    from engine.core.platform.program_paths import which

    program = which("epubcheck")
    if program:
        return [str(program)]
    java = which("java")
    base = Path(os.path.expanduser("~/.local/opt"))
    jars = sorted(base.glob("epubcheck*/epubcheck.jar"), reverse=True) if base.is_dir() else []
    return [str(java), "-jar", str(jars[0])] if java and jars else []


async def epubcheck_report(path: Path, context: ToolContext) -> str:
    """epubcheck's verdict, or the 'not installed' message with the command for this OS."""
    import tempfile

    from engine.formats.common.programs import ConversionFailed, run_program
    from engine.domains.arts.writing.publishing import parse_epubcheck_json

    command = find_epubcheck()
    if not command:
        return "epubcheck: " + (_require(context, ["epubcheck"]) or "not available")

    def run() -> str:
        with tempfile.TemporaryDirectory(prefix="carlegid-epubcheck-") as folder:
            work = Path(folder)
            report = work / "report.json"
            try:
                run_program([*command, str(path), "--json", str(report)], work, timeout_s=300,
                            readable=[path.parent, Path(command[-1]).parent])
            except ConversionFailed:
                pass                                                  # exit code 1 = errors found: read the report
            if not report.is_file():
                return "epubcheck produced no report"
            verdict = parse_epubcheck_json(report.read_text(encoding="utf-8", errors="replace"))
            head = "epubcheck: valid" if verdict["valid"] else "epubcheck: NOT valid"
            return "\n".join([f"{head} {verdict['counts']}", *verdict["messages"]])

    return await asyncio.to_thread(run)
