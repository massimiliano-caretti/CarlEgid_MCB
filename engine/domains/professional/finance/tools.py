"""
Tools of the "finance" domain agent (engine/domains/professional/finance/agent.py; the computations are in
engine/domains/professional/finance). They exist only in the agent's runs; the simple reads of bank, accounting and tax files stay
in the main loop through financial_files / fiscal_files.

  fin_budget  bank files (CBI, camt, MT940, OFX, QIF) and bank CSV / XLSX exports: categories, monthly totals,
              recurring payments, anomalies; the categorised movements exported as CSV
  fin_loan    amortisation (French / Italian), early repayment, surroga, TAEG; the schedule exported as CSV
  fin_invest  XIRR, fee drag, inflation-adjusted values, returns, capital-gains tax and stamp duty by tax year
  fin_tax     the versioned Italian tax tables: IRPEF estimate, 730 / Redditi PF checklist, IMU, ISEE estimate,
              regime forfettario; a year that is not in the tables is refused
  fin_ledger  account balances of hledger journals, beancount ledgers and GnuCash books
  fin_rates   ECB exchange rates and the Eurostat HICP index of Italy (public, anonymous, declared)

Every number comes from code and every result carries "Technical calculation, not financial or tax advice.". Files are
only read; new CSV files go to the chat's outputs folder under a free name (never an existing file). Nothing sends
money: transfer files are written by financial_files and never sent. Owner only.
"""

from __future__ import annotations

import asyncio
import csv
import inspect
import io
import json
from pathlib import Path

import httpx

from engine.domains.framework import dependencies, online
from engine.coding.workspace.paths import resolve_code_path
from engine.core.i18n import msg
from engine.formats.finance.common import FinanceError, mark_financial
from engine.domains.professional.finance import NOTICE, PersonalFinanceError, budget, invest, ledgers, loans, rates, tables, taxes
from engine.domains.professional.finance import tools_schemas as defs
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, path_list
from engine.domains.framework.domain_tool import DomainTool, finish, to_json
from engine.tools.files.files import is_sensitive_path
from engine.tools.media.subtitles import unique_output
from engine.formats.common.budget import check_size
from engine.core.service_views import SettingsView


def _agent():
    from engine.domains.professional.finance.agent import AGENT
    return AGENT


def finance_settings(settings):
    from engine.core.settings import PersonalFinanceSettings

    return getattr(settings, "personal_finance", None) or PersonalFinanceSettings()


def _finish(context: ToolContext, data, files: list[Path] | None = None) -> ToolResult:
    text = to_json(data) if not isinstance(data, str) else data
    if NOTICE not in text:
        text += "\n" + NOTICE
    return finish(context, text, files)


def _write_output(context: ToolContext, stem: str, suffix: str, content: str) -> Path:
    target = unique_output(context.workspace / "outputs", stem, suffix)
    target.write_text(content, encoding="utf-8")
    return target


def _call(function, inputs: dict, **fixed):
    """function(**fixed, **inputs) with a readable error for an unknown input name."""
    accepted = [n for n, p in inspect.signature(function).parameters.items()
                if p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY) and n not in fixed]
    unknown = sorted(set(inputs) - set(accepted))
    if unknown:
        raise PersonalFinanceError(f"unknown input(s) {', '.join(unknown)}; accepted: {', '.join(accepted)}")
    return function(**fixed, **inputs)


def _inputs(arguments: dict) -> dict:
    inputs = arguments.get("inputs") or {}
    if isinstance(inputs, str):                       # some models send the object as a JSON string
        inputs = json.loads(inputs)
    if not isinstance(inputs, dict):
        raise PersonalFinanceError("inputs must be an object")
    return dict(inputs)


class _FinanceTool(DomainTool):
    group = "finance"
    owner_only = True
    read_only = False
    actions: tuple[str, ...] = ()

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = str(arguments.get("action") or "")
        if self.actions and action not in self.actions:
            return ToolResult.failure(f"{self.name}: action must be one of {', '.join(self.actions)}")
        try:
            return await self.act(action, arguments, context)
        except (PersonalFinanceError, FinanceError, ValueError, TypeError, KeyError, FileNotFoundError,
                OSError, httpx.HTTPError) as exc:
            return ToolResult.failure(f"{self.name} {action}: {exc}")

    async def act(self, action: str, a: dict, context: ToolContext) -> ToolResult:   # pragma: no cover
        raise NotImplementedError


class _FileReadingTool(_FinanceTool):
    path_scope = PATH_SCOPE_READ
    reads_external_files = True                 # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path", "paths")

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        paths = [arguments.get("path")] + path_list(arguments.get("paths"))
        return any(is_sensitive_path(str(p), context) for p in paths if p)

    def _paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        raw = path_list(arguments.get("paths"))
        if arguments.get("path"):
            raw.insert(0, arguments["path"])
        if not raw:
            raise PersonalFinanceError("give the file(s) in path / paths")
        services: SettingsView = context.services
        limit = int(finance_settings(services.settings).max_file_mb) * 1024 * 1024
        paths = []
        for item in raw:
            path = resolve_code_path(str(item), context)
            if not path.is_file():
                raise FileNotFoundError(f"file not found: {path}")
            check_size(path, limit, PersonalFinanceError, "{name} is larger than the personal_finance.max_file_mb limit")
            paths.append(path)
        return paths


# --------------------------------------------------------------------------- #
# Budget
# --------------------------------------------------------------------------- #

class FinBudgetTool(_FileReadingTool):
    name = "fin_budget"
    actions = defs.BUDGET_ACTIONS
    description = defs.BUDGET_DESCRIPTION
    input_schema = defs.BUDGET_SCHEMA
    operation_key = "action"
    operations = defs.BUDGET_OPERATIONS
    annotations = defs.BUDGET_ANNOTATIONS

    async def act(self, action: str, a: dict, context: ToolContext) -> ToolResult:
        paths = self._paths(a, context)
        await context.status(msg("Reading the bank movements of {name}", name=", ".join(p.name for p in paths)))
        columns = a.get("columns") or None
        order = str(a.get("date_order") or "dmy")
        sources, entries = [], []
        for path in paths:
            mark_financial(context, path.name)
            kind, found = await asyncio.to_thread(budget.load_movements, path, columns, order)
            sources.append({"file": path.name, "format": kind, "movements": len(found)})
            entries += found
        if a.get("date_from"):
            entries = [e for e in entries if e.date >= str(a["date_from"])[:10]]
        if a.get("date_to"):
            entries = [e for e in entries if e.date <= str(a["date_to"])[:10]]
        if not entries:
            raise PersonalFinanceError("no movements in the files (or in the dates asked)")
        budget.categorise(entries, a.get("rules") or None)
        data: dict = {"sources": sources}
        files = []
        if action == "summary":
            data["summary"] = budget.summary(entries)
        elif action == "recurring":
            data["recurring"] = budget.recurring(entries)
            data["yearly_total"] = round(sum(r["yearly_cost"] for r in data["recurring"]), 2)
        elif action == "anomalies":
            data["anomalies"] = budget.anomalies(entries)
        elif action == "movements":
            data["movements"] = [{"date": e.date, "amount": round(e.amount, 2), "category": e.category,
                                  "payee": e.counterparty, "description": e.description[:80]}
                                 for e in sorted(entries, key=lambda e: e.date)[-300:]]
        else:
            files.append(_write_output(context, "budget_movements", ".csv", budget.to_csv(entries)))
            data["written"] = files[0].name
        data["notice"] = NOTICE
        return _finish(context, data, files)


# --------------------------------------------------------------------------- #
# Loans, investments, taxes
# --------------------------------------------------------------------------- #

class FinLoanTool(_FinanceTool):
    name = "fin_loan"
    actions = tuple(defs.LOAN_OPERATIONS)
    description = defs.LOAN_DESCRIPTION
    input_schema = defs.LOAN_SCHEMA
    operation_key, operation_args = "action", "inputs"
    operations = defs.LOAN_OPERATIONS
    annotations = defs.LOAN_ANNOTATIONS

    async def act(self, action: str, a: dict, context: ToolContext) -> ToolResult:
        inputs = _inputs(a)
        function = {"schedule": loans.schedule, "early_repayment": loans.early_repayment,
                    "surroga": loans.surroga, "taeg": loans.taeg}[action]
        data = _call(function, inputs)
        files = []
        rows = data.pop("rows_all", None)
        if rows and a.get("export"):
            out = io.StringIO()
            writer = csv.writer(out, delimiter=";")
            writer.writerow(["period", "instalment", "interest", "principal", "balance"])
            for r in rows:
                writer.writerow([r["period"]] + [f"{r[k]:.2f}" for k in ("instalment", "interest", "principal",
                                                                          "balance")])
            files.append(_write_output(context, "amortisation_schedule", ".csv", out.getvalue()))
            data["written"] = files[0].name
            data.pop("schedule", None)
        return _finish(context, data, files)


class FinInvestTool(_FinanceTool):
    name = "fin_invest"
    actions = tuple(defs.INVEST_OPERATIONS)
    description = defs.INVEST_DESCRIPTION
    input_schema = defs.INVEST_SCHEMA
    operation_key, operation_args = "action", "inputs"
    operations = defs.INVEST_OPERATIONS
    annotations = defs.OFFLINE_COMPUTE

    async def act(self, action: str, a: dict, context: ToolContext) -> ToolResult:
        inputs = _inputs(a)
        function = {"xirr": invest.xirr, "growth": invest.growth, "real_value": invest.real_value,
                    "returns": invest.returns, "capital_gains": taxes.capital_gains,
                    "stamp_duty": taxes.stamp_duty}[action]
        return _finish(context, _call(function, inputs))


class FinTaxTool(_FinanceTool):
    name = "fin_tax"
    actions = tuple(defs.TAX_OPERATIONS)
    description = defs.TAX_DESCRIPTION
    input_schema = defs.TAX_SCHEMA
    operation_key, operation_args = "action", "inputs"
    operations = defs.TAX_OPERATIONS
    annotations = defs.OFFLINE_COMPUTE

    async def act(self, action: str, a: dict, context: ToolContext) -> ToolResult:
        if action == "tables":
            return _finish(context, {"tables": tables.overview(), "notice": NOTICE})
        if a.get("year") not in (None, ""):
            year = int(a["year"])
        elif a.get("return_year") not in (None, ""):
            year = int(a["return_year"]) - 1
        else:
            raise PersonalFinanceError("give year (the tax year) or return_year (the year of the 730 / Redditi "
                                       "return); never assume one")
        inputs = _inputs(a)
        if action in ("irpef", "isee"):
            mark_financial(context, f"fin_tax {action}")
        function = {"irpef": taxes.irpef_estimate, "checklist": taxes.checklist, "imu": taxes.imu,
                    "isee": taxes.isee_estimate, "forfettario": taxes.forfettario}[action]
        return _finish(context, _call(function, inputs, year=year))


# --------------------------------------------------------------------------- #
# Ledgers
# --------------------------------------------------------------------------- #

class FinLedgerTool(_FileReadingTool):
    name = "fin_ledger"
    actions = ("balances",)
    description = defs.LEDGER_DESCRIPTION
    input_schema = defs.LEDGER_SCHEMA
    annotations = defs.OFFLINE_COMPUTE

    async def act(self, action: str, a: dict, context: ToolContext) -> ToolResult:
        path = self._paths(a, context)[0]
        kind = ledgers.ledger_kind(path)
        needs = {"hledger": ["hledger"], "beancount": ["beancount"]}.get(kind, [])
        if needs:
            services: SettingsView = context.services
            problem = dependencies.require(_agent(), needs, services.settings)
            if problem:
                return ToolResult.failure(problem)
        await context.status(msg("Reading the accounting book {name}", name=path.name))
        mark_financial(context, path.name)
        program = dependencies._program("hledger") if kind == "hledger" else ""
        data = await asyncio.to_thread(ledgers.balances, path, hledger_program=program)
        return _finish(context, data)


# --------------------------------------------------------------------------- #
# Public rates online
# --------------------------------------------------------------------------- #

class FinRatesTool(_FinanceTool):
    name = "fin_rates"
    actions = tuple(defs.RATES_OPERATIONS)
    description = defs.RATES_DESCRIPTION
    input_schema = defs.RATES_SCHEMA
    operation_key = "action"
    operations = defs.RATES_OPERATIONS
    annotations = defs.RATES_ANNOTATIONS

    async def act(self, action: str, a: dict, context: ToolContext) -> ToolResult:
        from engine.domains.professional.finance.agent import SERVICES

        services: SettingsView = context.services
        settings = finance_settings(services.settings)
        if action == "fx":
            if not a.get("currency") or not a.get("date"):
                raise PersonalFinanceError("fx needs currency and date")
            refusal = await online.ensure_online(context, SERVICES["ecb"], f"EUR/{str(a['currency']).upper()[:3]} "
                                                                           "reference rate")
            if refusal:
                return ToolResult.failure(refusal)
            data = await rates.ecb_rates(a["currency"], a["date"], a.get("date_to"), float(settings.timeout_s))
        else:
            if not a.get("month_from") or not a.get("month_to"):
                raise PersonalFinanceError("inflation needs month_from and month_to (YYYY-MM)")
            refusal = await online.ensure_online(context, SERVICES["eurostat"], "HICP price index of Italy")
            if refusal:
                return ToolResult.failure(refusal)
            data = await rates.hicp_index(str(a["month_from"]), str(a["month_to"]), dataset=settings.hicp_dataset,
                                          item=settings.hicp_item, unit=settings.hicp_unit,
                                          timeout=float(settings.timeout_s))
        data["notice"] = NOTICE
        return _finish(context, data)
