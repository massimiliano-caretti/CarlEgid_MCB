"""
Tools of the "business" domain agent (engine/domains/professional/business/agent.py; the computations are in engine/domains/professional/business,
the electronic invoices in engine/formats/fiscal). They exist only in the agent's runs, except business_calc, the quick
calculator that stays in the main loop as a keyword-only tool ("break-even with 12,000 of fixed costs", "markup
from a 40% margin", "ROAS", "LTV / CAC"). Every number they return is computed by code, never by the model.

  business_calc              break-even, margin / markup, unit economics, market size (TAM / SAM / SOM), NPV / IRR,
                             quote totals (+ the Markdown table create_document turns into DOCX / PDF)
  business_plan              a monthly projection (revenue, costs, EBITDA, loans, tax, cash flow) -> CSV + XLSX
  business_kpi               KPIs of a shop / ads / analytics export (CSV, Excel, ODS), totals and groups (no file)
  business_dashboard         the same KPIs as an offline HTML dashboard + CSV in the chat's outputs folder
  business_crm               contacts, deals, pipeline, follow-ups kept on this computer (archived, never deleted)
  business_content_calendar  a content calendar (channels x weekdays x themes) as CSV + iCalendar
  business_invoice_check     a FatturaPA invoice (.xml / .p7m): the checks of engine/formats/fiscal + the official XSD, offline
  business_statistics        public Eurostat figures for market sizing (online, declared)
  business_competitors       competitor table + report from sourced cells (competitor_tool.py)

Files go to the chat's outputs folder under free names (never over a file); nothing reads or writes outside the
paths the user gives. Business files and the CRM mark the chat as holding financial data (engine/security/privacy/sensitive).
"""

from __future__ import annotations

import asyncio
import csv
import json
from pathlib import Path

from engine.coding.workspace.paths import resolve_code_path
from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, truncate
from engine.domains.framework.domain_tool import DomainTool, finish, readable_file, to_json  # noqa: F401
from engine.domains.professional.business import tools_schemas as defs
from engine.tools.files.files import is_sensitive_path
from engine.tools.media.subtitles import unique_output
from engine.domains.professional.business.main_tools import (  # noqa: F401  (re-exported: every old name stays here)
    CALC_KINDS, BusinessCalcTool, _agent, _BusinessTool, _finish, _require)
from engine.core.service_views import SettingsView

MAX_FILE_BYTES = 200 * 1024 * 1024


def _mark(context: ToolContext, source: str) -> None:
    from engine.security.privacy.sensitive import FINANCIAL, mark_sensitive

    mark_sensitive(context, FINANCIAL, source)


def _outputs(context: ToolContext) -> Path:
    return context.workspace / "outputs"


def _readable(raw: str, context: ToolContext) -> Path:
    return readable_file(raw, context, max_bytes=MAX_FILE_BYTES,
                         too_large=f"{{name}} is larger than {MAX_FILE_BYTES // 1048576} MB", missing_error=ValueError)


def _write_csv(target: Path, columns, rows) -> None:
    with target.open("w", encoding="utf-8-sig", newline="") as handle:          # BOM: Excel opens it as UTF-8
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(columns)
        writer.writerows(rows)


def _write_xlsx(target: Path, sheets: list[tuple[str, list, list]]) -> str:
    """An .xlsx with one sheet per (name, columns, rows); "" when written, else why not (openpyxl missing)."""
    try:
        from openpyxl import Workbook
    except ImportError:
        return "openpyxl is not installed: XLSX not written (the CSV has the same table)"
    workbook = Workbook()
    workbook.remove(workbook.active)
    for name, columns, rows in sheets:
        sheet = workbook.create_sheet(name[:31])
        sheet.append(list(columns))
        for row in rows:
            sheet.append(list(row))
        sheet.freeze_panes = "B2"
    workbook.save(target)
    return ""


# --------------------------------------------------------------------------- #
# Projection
# --------------------------------------------------------------------------- #

class BusinessPlanTool(_BusinessTool):
    name = "business_plan"
    description = defs.PLAN_DESCRIPTION
    input_schema = defs.PLAN_SCHEMA
    annotations = defs.NEW_FILES

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.professional.business import BusinessError, plan

        try:
            spec = arguments.get("plan")
            result = plan.projection(spec)
        except (BusinessError, ValueError) as exc:
            return ToolResult.failure(f"business_plan: {exc}")
        await context.status(msg("Writing the business plan tables"))
        stem = str(arguments.get("name") or "business_plan")[:80]
        columns = list(plan.PROJECTION_COLUMNS)
        rows = [[row[c] for c in columns] for row in result["rows"]]
        csv_target = unique_output(_outputs(context), stem, ".csv")
        _write_csv(csv_target, columns, rows)
        files = [csv_target]
        xlsx_target = unique_output(_outputs(context), stem, ".xlsx")
        year_columns = ["year", *next(iter(result["years"].values())).keys()]
        year_rows = [[year, *values.values()] for year, values in result["years"].items()]
        assumptions = [[key, json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value]
                       for key, value in spec.items()]
        problem = await asyncio.to_thread(_write_xlsx, xlsx_target, [("Monthly", columns, rows),
                                                                     ("Years", year_columns, year_rows),
                                                                     ("Assumptions", ["key", "value"], assumptions)])
        if not problem:
            files.append(xlsx_target)
        first = result["rows"][:12]
        text = (f"business_plan (computed): {result['summary']['months']} months from {result['summary']['start']}\n"
                f"Summary: {to_json(result['summary'])}\nYears: {to_json(result['years'])}\n"
                + (f"Loans: {to_json(result['loans'])}\n" if result["loans"] else "")
                + f"Assumptions: {to_json(result['assumptions'])}\n"
                f"First months (period, revenue, EBITDA, cash balance): "
                + "; ".join(f"{r['period']} {r['revenue']:,.2f} / {r['ebitda']:,.2f} / {r['cash_balance']:,.2f}"
                            for r in first)
                + "\nWritten: " + ", ".join(str(f) for f in files) + (f"\n{problem}" if problem else ""))
        return _finish(context, text, files)


# --------------------------------------------------------------------------- #
# KPIs and dashboard
# --------------------------------------------------------------------------- #

class _KpiBase(_BusinessTool):
    path_scope = PATH_SCOPE_READ
    reads_external_files = True               # its result holds the file's figures: fenced when the file came from outside

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return bool(arguments.get("path")) and is_sensitive_path(str(arguments["path"]), context)

    async def _analyse(self, arguments: dict, context: ToolContext) -> tuple[Path, dict]:
        from engine.domains.professional.business import kpi

        path = _readable(arguments.get("path"), context)
        if path.suffix.lower() in (".xlsx", ".xlsm"):
            problem = _require(context, ["openpyxl"])
            if problem:
                raise ValueError(problem)
        _mark(context, path.name)
        await context.status(msg("Reading the KPIs of {name}", name=path.name))
        columns = arguments.get("columns") or None
        if columns is not None and not isinstance(columns, dict):
            raise ValueError("columns: an object field -> column name")
        result = await asyncio.to_thread(kpi.analyse, path, columns, str(arguments.get("group_by") or ""),
                                         arguments.get("sheet") or None)
        return path, result


class BusinessKpiTool(_KpiBase):
    name = "business_kpi"
    read_only = True
    description = defs.KPI_DESCRIPTION
    input_schema = defs.KPI_SCHEMA
    annotations = defs.OFFLINE_COMPUTE

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.professional.business import BusinessError

        try:
            _path, result = await self._analyse(arguments, context)
        except (BusinessError, ValueError, OSError) as exc:
            return ToolResult.failure(f"business_kpi: {exc}")
        return _finish(context, f"business_kpi (computed):\n{to_json(result)}")


class BusinessDashboardTool(_KpiBase):
    name = "business_dashboard"
    description = defs.DASHBOARD_DESCRIPTION
    input_schema = defs.DASHBOARD_SCHEMA
    annotations = defs.NEW_FILES

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.professional.business import BusinessError, kpi

        try:
            path, result = await self._analyse(arguments, context)
        except (BusinessError, ValueError, OSError) as exc:
            return ToolResult.failure(f"business_dashboard: {exc}")
        stem = f"{path.stem}_dashboard"
        page = unique_output(_outputs(context), stem, ".html")
        page.write_text(kpi.dashboard_html(result, str(arguments.get("title") or "")[:200],
                                           str(arguments.get("metric") or "")), encoding="utf-8")
        table = unique_output(_outputs(context), f"{path.stem}_kpi", ".csv")
        _write_csv(table, *kpi.group_table(result))
        return _finish(context, f"business_dashboard (computed): written {page} and {table}\n"
                                f"Totals: {to_json(result['totals'])}\nNotes: {to_json(result['notes'])}",
                       [page, table])


# --------------------------------------------------------------------------- #
# CRM
# --------------------------------------------------------------------------- #

CRM_ACTIONS = tuple(defs.CRM_OPERATIONS)


class BusinessCrmTool(_BusinessTool):
    name = "business_crm"
    description = defs.CRM_DESCRIPTION
    input_schema = defs.CRM_SCHEMA
    operation_key = "action"
    operations = defs.CRM_OPERATIONS
    annotations = defs.CRM_ANNOTATIONS

    def permission_summary(self, arguments: dict) -> str:
        return f"business_crm {arguments.get('action', '?')}: " + str(
            arguments.get("name") or arguments.get("title") or arguments.get("contact") or arguments.get("deal") or "")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.professional.business import BusinessError
        from engine.domains.professional.business.crm import CrmStore

        action = str(arguments.get("action") or "")
        services: SettingsView = context.services
        store = CrmStore(services.settings.paths.data_dir, context.user_id)
        a = arguments
        _mark(context, "business CRM")
        try:
            if action == "add_contact":
                result = await asyncio.to_thread(store.add_contact, a)
            elif action == "update_contact":
                result = await asyncio.to_thread(store.update_contact, a.get("contact") or a.get("name"), a)
            elif action == "find":
                found = await asyncio.to_thread(store.find, str(a.get("query") or ""), bool(a.get("archived")))
                result = {"count": len(found), "contacts": found[:100]}
            elif action == "add_deal":
                result = await asyncio.to_thread(store.add_deal, a)
            elif action == "update_deal":
                result = await asyncio.to_thread(store.update_deal, a.get("deal") or a.get("title"), a)
            elif action == "pipeline":
                result = await asyncio.to_thread(store.pipeline)
            elif action == "add_followup":
                result = await asyncio.to_thread(store.add_followup, a)
                result["reminder"] = ("to be reminded, offer the user a reminder with schedule_task on the due date "
                                      "(only with their OK)")
            elif action == "complete_followup":
                result = await asyncio.to_thread(store.complete_followup, a.get("followup"))
            elif action == "due":
                result = await asyncio.to_thread(store.due, int(a.get("days") or 7))
            elif action == "export":
                what = str(a.get("what") or "contacts")
                columns, rows = await asyncio.to_thread(store.export_rows, what)
                target = unique_output(_outputs(context), f"crm_{what}", ".csv")
                _write_csv(target, columns, rows)
                return _finish(context, f"business_crm export: {len(rows)} {what} written to {target}", [target])
            else:
                return ToolResult.failure("action must be one of " + ", ".join(CRM_ACTIONS))
        except (BusinessError, ValueError, OSError) as exc:
            return ToolResult.failure(f"business_crm {action}: {exc}")
        return _finish(context, f"business_crm {action}:\n{to_json(result)}")


# --------------------------------------------------------------------------- #
# Content calendar
# --------------------------------------------------------------------------- #

class BusinessContentCalendarTool(_BusinessTool):
    name = "business_content_calendar"
    description = defs.CALENDAR_DESCRIPTION
    input_schema = defs.CALENDAR_SCHEMA
    annotations = defs.NEW_FILES

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.professional.business import BusinessError, content

        try:
            rows = content.build(arguments.get("start"), arguments.get("weeks") or 4,
                                 arguments.get("channels"),
                                 arguments.get("themes"), arguments.get("events"))
        except (BusinessError, ValueError) as exc:
            return ToolResult.failure(f"business_content_calendar: {exc}")
        stem = str(arguments.get("name") or "content_calendar")[:80]
        table = unique_output(_outputs(context), stem, ".csv")
        _write_csv(table, content.COLUMNS, [[row[c] for c in content.COLUMNS] for row in rows])
        calendar = unique_output(_outputs(context), stem, ".ics")
        calendar.write_text(content.to_ics(rows, stem), encoding="utf-8", newline="")
        per_channel: dict[str, int] = {}
        for row in rows:
            per_channel[row["channel"]] = per_channel.get(row["channel"], 0) + 1
        preview = "\n".join(f"{r['date']} {r['weekday']} {r['time']} {r['channel']}: {r['theme']} ({r['format']})"
                            for r in rows[:20])
        return _finish(context, f"business_content_calendar: {len(rows)} posts {to_json(per_channel)}; written "
                                f"{table} and {calendar}\n{preview}" + ("\n..." if len(rows) > 20 else ""),
                       [table, calendar])


# --------------------------------------------------------------------------- #
# FatturaPA check (engine/formats/fiscal)
# --------------------------------------------------------------------------- #

class BusinessInvoiceCheckTool(_BusinessTool):
    name = "business_invoice_check"
    read_only = True
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path", "xsd")
    reads_external_files = True
    description = defs.INVOICE_DESCRIPTION
    input_schema = defs.INVOICE_SCHEMA
    annotations = defs.OFFLINE_COMPUTE

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return bool(arguments.get("path")) and is_sensitive_path(str(arguments["path"]), context)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.fiscal import describe_path
        from engine.formats.fiscal.schema import SchemaUnavailable, find_xsd, invoice_bytes, validate

        try:
            path = _readable(arguments.get("path"), context)
        except ValueError as exc:
            return ToolResult.failure(f"business_invoice_check: {exc}")
        _mark(context, path.name)
        await context.status(msg("Checking the invoice {name}", name=path.name))
        services: SettingsView = context.services
        try:
            from engine.tools.formats.fiscal import fiscal_settings

            mask = bool(getattr(fiscal_settings(services.settings), "mask_personal_ids", True))
            checks = await asyncio.to_thread(describe_path, path, 1, 120, 1, mask)
        except (ValueError, OSError) as exc:
            return ToolResult.failure(f"business_invoice_check: {exc}")
        explicit = arguments.get("xsd")
        xsd = find_xsd(resolve_code_path(str(explicit), context) if explicit else None)
        if xsd is None:
            if explicit:
                schema_text = f"Schema check NOT done: {explicit} not found."
            else:
                missing = _require(context, ["fatturapa_xsd"])
                schema_text = ("Schema check NOT done: the official FatturaPA XSD is not on this computer. "
                               + (missing or ""))
        else:
            problem = _require(context, ["lxml"])
            if problem:
                schema_text = f"Schema check NOT done: {problem}"
            else:
                try:
                    data = await asyncio.to_thread(invoice_bytes, path)
                    errors = await asyncio.to_thread(validate, data, xsd)
                    schema_text = (f"Schema check against {xsd.name}: VALID" if not errors else
                                   f"Schema check against {xsd.name}: {len(errors)} errors\n" +
                                   "\n".join(f"  {e}" for e in errors))
                except SchemaUnavailable as exc:
                    schema_text = f"Schema check NOT done: {exc}"
                except Exception as exc:                          # a broken .p7m, an unreadable XML
                    schema_text = f"Schema check NOT done: {exc}"
        return ToolResult(truncate(f"{schema_text}\n\n{checks}", services.settings.agent.max_tool_output_chars))


# --------------------------------------------------------------------------- #
# Public statistics (Eurostat)
# --------------------------------------------------------------------------- #

class BusinessStatisticsTool(_BusinessTool):
    name = "business_statistics"
    group = "web"
    read_only = True
    description = defs.STATISTICS_DESCRIPTION
    input_schema = defs.STATISTICS_SCHEMA
    annotations = defs.STATISTICS_ANNOTATIONS

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework import online
        from engine.domains.professional.business import BusinessError, eurostat
        from engine.domains.humanities.geography import GeographyError, fetch_json

        try:
            filters = arguments.get("filters") or {}
            if not isinstance(filters, dict):
                raise BusinessError("filters: an object dimension -> code(s)")
            url = eurostat.data_url(str(arguments.get("dataset") or ""), filters, arguments.get("last_periods"))
        except (BusinessError, ValueError) as exc:
            return ToolResult.failure(f"business_statistics: {exc}")
        service = next(s for s in _agent().online if s.key == "eurostat")
        refusal = await online.ensure_online(context, service, f"dataset {arguments.get('dataset')}")
        if refusal:
            return ToolResult.failure(refusal)
        try:
            data = await fetch_json(url, max_bytes=eurostat.MAX_BYTES)
            result = eurostat.parse(data, str(arguments.get("dataset")))
        except (GeographyError, BusinessError) as exc:
            return ToolResult.failure(f"business_statistics: {exc}")
        services: SettingsView = context.services
        return ToolResult(truncate(f"business_statistics (Eurostat, public data):\n{to_json(result)}",
                                   services.settings.agent.max_tool_output_chars))


AGENT_TOOLS = (BusinessCalcTool, BusinessPlanTool, BusinessKpiTool, BusinessDashboardTool, BusinessCrmTool,
               BusinessContentCalendarTool, BusinessInvoiceCheckTool, BusinessStatisticsTool)
