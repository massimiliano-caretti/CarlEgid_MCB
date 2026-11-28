"""
Italian tax files (engine/formats/fiscal) as a tool.

  fiscal_files   read (path = an invoice .xml / .xml.p7m, a .zip or folder of invoices, an SdI notification, a LIPE
                 or receipts XML, a CU / 770 / F24 fixed-width supply: readable view + checks), summary (a CSV and an
                 XLSX table of many invoices in the chat's outputs folder, the XLSX through the create_spreadsheet
                 helper), create_invoice (FatturaPA XML from a JSON description, checked before it is written),
                 check_f24 (totals and formats of F24 rows given as data)

inspect_fiscal(): what inspect_file shows for these files. Every read marks the turn as having seen financial data
(engine/security/privacy/sensitive.mark_sensitive) and every result ends with "technical check, not tax advice".
Not a core tool: engine/agents/tool_choice/tool_selector/ offers it only when the request names these files.
"""

from __future__ import annotations

import asyncio
import csv
import json
from pathlib import Path

from engine.coding.workspace.paths import resolve_code_path
from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult, path_list, truncate
from engine.tools.files.files import is_sensitive_path
from engine.tools.formats import fiscal_schemas as schemas
from engine.tools.media.subtitles import unique_output
from engine.core.service_views import SettingsView


def fiscal_settings(settings):
    from engine.core.settings import FiscalSettings

    return getattr(settings, "fiscal", None) or FiscalSettings()


def masked(text: str, context: ToolContext) -> str:
    """The text with a person's codice fiscale and the IBANs masked (unless fiscal.mask_personal_ids is off)."""
    from engine.formats.fiscal.ids import mask_personal_ids

    services: SettingsView = context.services
    return mask_personal_ids(text) if getattr(fiscal_settings(services.settings), "mask_personal_ids", True) \
        else text


def _mark(context: ToolContext, path: Path) -> None:
    from engine.security.privacy.sensitive import mark_sensitive

    mark_sensitive(context, "financial", str(path))


async def inspect_fiscal(path: Path, context: ToolContext) -> ToolResult:
    from engine.formats.fiscal import describe_path

    services: SettingsView = context.services
    settings = fiscal_settings(services.settings)
    _mark(context, path)
    try:
        text = await asyncio.to_thread(describe_path, path, int(settings.max_full), int(settings.max_lines),
                                       int(settings.max_invoices), bool(getattr(settings, "mask_personal_ids", True)))
    except (ValueError, OSError) as exc:
        return ToolResult.failure(f"file not read: {exc}")
    return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars))


class FiscalFilesTool(Tool):
    name = "fiscal_files"
    group = "documents"
    path_scope = "file_read"
    path_arguments = ("path", "paths")             # summary reads every file of paths: the path rules see them all
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    description = schemas.DESCRIPTION
    input_schema = schemas.INPUT_SCHEMA
    operations, operation_key = schemas.OPERATIONS, "action"
    annotations = schemas.ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return any(is_sensitive_path(str(p), context) for p in [arguments.get("path"), *path_list(arguments.get("paths"))]
                   if p)

    def permission_summary(self, arguments: dict) -> str:
        return f"fiscal_files {arguments.get('action', '?')}: {arguments.get('path') or arguments.get('name') or ''}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.fiscal.fatturapa_write import InvoiceSpecError

        action = str(arguments.get("action") or "").lower()
        try:
            for key in ("invoice", "f24"):
                if isinstance(arguments.get(key), str):              # some models send the object as a JSON string
                    arguments = {**arguments, key: json.loads(arguments[key])}
            if action == "read":
                path = self._path(str(arguments.get("path") or ""), context)
                await context.status(msg("Checking the tax file {name}", name=path.name))
                return await inspect_fiscal(path, context)
            if action == "summary":
                return await self._summary(arguments, context)
            if action == "create_invoice":
                return await asyncio.to_thread(self._create, arguments, context)
            if action == "check_f24":
                from engine.formats.fiscal import NOTICE
                from engine.formats.fiscal.ade import check_f24

                report = check_f24(arguments.get("f24") or {})
                return ToolResult(masked(f"{report.text()}\n\n{NOTICE}", context))
        except (InvoiceSpecError, ValueError, OSError) as exc:
            return ToolResult.failure(str(exc))
        return ToolResult.failure("action must be read, summary, create_invoice or check_f24")

    @staticmethod
    def _path(raw: str, context: ToolContext) -> Path:
        path = resolve_code_path(raw, context)
        if not path.exists():
            raise ValueError(f"not found: {path}")
        return path

    async def _summary(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.fiscal import NOTICE, FiscalRead, read_path
        from engine.formats.fiscal.fatturapa import SUMMARY_HEADER, summary_rows

        services: SettingsView = context.services
        settings = fiscal_settings(services.settings)
        sources = [p for p in [arguments.get("path"), *path_list(arguments.get("paths"))] if p]
        if not sources:
            raise ValueError("summary needs path (a folder, zip or file) or paths")
        result = FiscalRead()
        for source in sources:
            path = self._path(str(source), context)
            _mark(context, path)
            await asyncio.to_thread(read_path, path, int(settings.max_invoices), result)
        if not result.invoices:
            problems = "; ".join(result.problems[:5])
            raise ValueError("no FatturaPA invoice found" + (f" ({problems})" if problems else ""))
        rows = summary_rows(result.invoices)
        stem = str(arguments.get("name") or "invoices_summary")
        target = unique_output(context.workspace / "outputs", stem, ".csv")
        with target.open("w", encoding="utf-8-sig", newline="") as handle:     # BOM: Excel opens it as UTF-8
            writer = csv.writer(handle, delimiter=";")
            writer.writerow(SUMMARY_HEADER)
            writer.writerows(rows)
        files = [target]
        xlsx_note = await self._xlsx(rows, target, context)
        if xlsx_note.endswith(".xlsx"):
            files.append(Path(xlsx_note))
        totals = [sum(row[i] for row in rows) for i in (9, 10, 11)]
        errors = sum(row[16] for row in rows)
        text = (f"Summary of {len(rows)} documents from {len(result.invoices)} invoice files: {target}"
                f"{' and ' + xlsx_note if xlsx_note.endswith('.xlsx') else ' (' + xlsx_note + ')'}\n"
                f"Taxable {totals[0]:,.2f}, VAT {totals[1]:,.2f}, total {totals[2]:,.2f} (mixed currencies are not "
                f"converted); {errors} check errors in total")
        if result.problems:
            text += "\nNot read:\n" + "\n".join(f"  {p}" for p in result.problems[:20])
        if result.skipped:
            text += f"\n{result.skipped} more files not read (fiscal.max_invoices)"
        return ToolResult(f"{text}\n\n{NOTICE}", files=files)

    @staticmethod
    async def _xlsx(rows: list[list], csv_path: Path, context: ToolContext) -> str:
        """The same table as an .xlsx through the create_spreadsheet helper (its path, or why it was not made)."""
        from engine.formats.fiscal.fatturapa import SUMMARY_HEADER
        from engine.tools.code.execution import run_process
        from engine.tools.files.documents import HELPERS_DIR

        sum_formulas = {}
        last = len(rows) + 1
        for column in ("J", "K", "L", "M", "N", "O"):
            sum_formulas[f"{column}{last + 1}"] = f"=SUM({column}2:{column}{last})"
        spec = context.workspace / "scripts" / f"{csv_path.stem}_spec.json"
        spec.write_text(json.dumps({"sheets": [{"name": "Invoices", "rows": [SUMMARY_HEADER, *rows],
                                                "formulas": sum_formulas}]}, ensure_ascii=False), encoding="utf-8")
        target = unique_output(csv_path.parent, csv_path.stem, ".xlsx")        # never replaces an earlier .xlsx
        try:
            services: SettingsView = context.services
            code, output = await run_process([str(services.settings.agent.python_executable),
                                              str(HELPERS_DIR / "spreadsheet_builder.py"), str(spec), str(target)],
                                             context.workspace, 300)
        except OSError as exc:
            return f"XLSX not made: {exc}"
        return str(target) if code == 0 and target.is_file() else f"XLSX not made: {output.strip()[-300:]}"

    @staticmethod
    def _create(arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.fiscal import NOTICE
        from engine.formats.fiscal.fatturapa import describe_invoice
        from engine.formats.fiscal.fatturapa_write import create_invoice

        spec = arguments.get("invoice")
        if not isinstance(spec, dict):
            raise ValueError("create_invoice needs invoice = the JSON description of the invoice")
        data, invoice = create_invoice(spec)
        stem, _, suffix = invoice.source.rpartition(".")
        target = unique_output(context.workspace / "outputs", stem, f".{suffix}")
        target.write_bytes(data)
        invoice.source = target.name
        text = (f"Invoice XML written: {target} (to send it: through the SdI, an intermediary or the Agenzia delle "
                f"Entrate portal; sign it first if your channel requires a .p7m)\n\n{describe_invoice(invoice)}")
        services: SettingsView = context.services
        return ToolResult(truncate(masked(f"{text}\n\n{NOTICE}", context),
                                   services.settings.agent.max_tool_output_chars), files=[target])
