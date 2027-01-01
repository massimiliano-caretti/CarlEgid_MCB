"""The WritingPrintTool tool."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.arts.writing import tool_schemas as schemas
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.arts.writing.tools.common import _json, _outputs, _path, _require
from engine.core.service_views import SettingsView


class WritingPrintTool(DomainTool):
    name = "writing_print"
    group = "files"
    path_scope = "file_read"
    reads_external_files = True
    annotations = ToolAnnotations(destructive_hint=False, open_world_hint=False)
    description = schemas.PRINT_DESCRIPTION
    operation_key = "action"
    operations = schemas.PRINT_OPERATIONS
    input_schema = schemas.PRINT

    def permission_summary(self, arguments: dict) -> str:
        from engine.core.i18n import msg

        return msg("Print-ready book: {action} {path}", action=arguments.get("action", ""),
                   path=arguments.get("path", ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.writing import printready

        action = str(arguments.get("action") or "")
        trim = str(arguments.get("trim") or "")
        bleed = bool(arguments.get("bleed"))
        try:
            if action == "cover":
                return ToolResult(_json(printready.cover(trim, int(arguments.get("pages") or 0),
                                                         str(arguments.get("paper") or "white"))))
            path = _path(arguments, context)
            if path is None or not path.is_file():
                return ToolResult.failure(f"file not found: {path}")
            if action == "check":
                result = await asyncio.to_thread(printready.check_pdf, path, trim, bleed,
                                                 str(arguments.get("paper") or "white"))
                return ToolResult(_json(result))
            if action == "build":
                return await self._build(path, trim, bleed, arguments, context)
        except (printready.PrintError, ValueError, OSError) as exc:
            return ToolResult.failure(f"writing_print: {exc}")
        except Exception as exc:                        # pypdf's own errors on a damaged PDF
            return ToolResult.failure(f"writing_print: the PDF could not be read ({type(exc).__name__}: {exc})")
        return ToolResult.failure("action must be check, build or cover")

    async def _build(self, path: Path, trim: str, bleed: bool, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.common.programs import ConversionFailed, conversion_timeout, run_program
        from engine.domains.arts.writing import printready
        from engine.domains.arts.writing.convert import PANDOC_FROM, find_pandoc

        if path.suffix.lower() not in PANDOC_FROM or path.suffix.lower() == ".tex":
            return ToolResult.failure("build reads Markdown, DOCX, ODT, RTF, HTML or EPUB")
        services: SettingsView = context.services
        pandoc = find_pandoc(services.settings)
        if not pandoc:
            return ToolResult.failure(_require(context, ["pandoc"]) or "Pandoc is not installed")
        pages = int(arguments.get("pages") or 200)
        target = _outputs(context, path.stem + "_print", ".tex")
        with tempfile.TemporaryDirectory(prefix="carlegid-print-") as folder:
            work = Path(folder)
            produced = work / "book.tex"
            command = printready.build_command(pandoc, path.resolve(), produced, trim, pages, bleed,
                                               str(arguments.get("font") or ""))
            try:
                await asyncio.to_thread(run_program, command, work, timeout_s=conversion_timeout(path),
                                        readable=[path.resolve()])
            except ConversionFailed as exc:
                return ToolResult.failure(f"pandoc failed: {exc}")
            if not produced.is_file():
                return ToolResult.failure("pandoc wrote no LaTeX file")
            target.write_bytes(produced.read_bytes())
        size = printready.page_size(printready.trim_size(trim), bleed)
        return ToolResult(
            f"Written {target}: LaTeX of the interior, page {size[0]:.3f} x {size[1]:.3f} in "
            f"({'trim + bleed' if bleed else 'trim'}), margins for about {pages} pages "
            f"{printready.margins(pages, bleed)}. Next: compile_latex with engine lualatex, then writing_print "
            "check on the PDF (the gutter depends on the real page count).", files=[target])
