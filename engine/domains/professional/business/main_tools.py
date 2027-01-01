"""
The business agent's main-loop tool (business.md `main_tools`, I217 M2 g): business_calc, and the base class and
helpers every business tool shares (engine/domains/professional/business/tools.py imports them from here). Kept
apart so that creating the main-loop tool at startup imports this module and the schemas only, not the files,
spreadsheets, invoices and statistics of the agent's other tools; the calculations load when it runs.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.domain_tool import DomainTool, finish, to_json
from engine.domains.professional.business import tools_schemas as defs
from engine.tools.framework.base import ToolContext, ToolResult
from engine.core.service_views import SettingsView


def _agent():
    from engine.domains.professional.business.agent import AGENT
    return AGENT


def _require(context: ToolContext, keys: list[str]) -> str:
    from engine.domains.framework import dependencies

    services: SettingsView = context.services
    return dependencies.require(_agent(), keys, services.settings)


def _finish(context: ToolContext, text: str, files: list[Path] | None = None) -> ToolResult:
    from engine.domains.professional.business import NOTICE

    return finish(context, f"{text}\n\n{NOTICE}", files)


class _BusinessTool(DomainTool):
    group = "documents"
    owner_only = True


# --------------------------------------------------------------------------- #
# Calculator (main loop + agent)
# --------------------------------------------------------------------------- #

CALC_KINDS = tuple(defs.CALC_OPERATIONS)


class BusinessCalcTool(_BusinessTool):
    name = "business_calc"
    read_only = True
    description = defs.CALC_DESCRIPTION
    input_schema = defs.CALC_SCHEMA
    operation_key = "kind"
    operations = defs.CALC_OPERATIONS
    annotations = defs.OFFLINE_COMPUTE

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.professional.business import BusinessError, plan

        a = arguments
        kind = str(a.get("kind") or "")
        try:
            if kind == "break_even":
                result = plan.break_even(a.get("fixed_costs"), a.get("price"), a.get("variable_cost"),
                                         a.get("variable_cost_pct"), a.get("target_profit") or 0,
                                         a.get("expected_units"), a.get("expected_revenue"))
            elif kind == "margin":
                result = plan.margin(a.get("cost"), a.get("price"), a.get("margin_pct"), a.get("markup_pct"),
                                     a.get("vat_rate"), a.get("discount_pct"))
            elif kind == "unit_economics":
                result = plan.unit_economics(a.get("arpu_month"), a.get("gross_margin_pct"), a.get("churn_pct_month"),
                                             a.get("cac"), a.get("marketing_spend"), a.get("new_customers"))
            elif kind == "market_size":
                result = plan.market_size(a.get("customers"), a.get("yearly_value"), a.get("filters"),
                                          a.get("share_pct"), a.get("reachable"), a.get("conversion_pct"),
                                          a.get("purchases_per_year", 1), a.get("price"), a.get("source") or "")
            elif kind == "npv_irr":
                result = plan.npv_irr(a.get("cash_flows"), a.get("rate_pct"))
            elif kind == "quote":
                given = a.get("stamp_duty")                     # false (the boolean) means no stamp duty
                stamp = "auto" if given in (None, "") else str(given).lower()
                result = plan.quote(a.get("lines"), a.get("discount_pct") or 0,
                                    22 if a.get("vat_rate") in (None, "") else a.get("vat_rate"),
                                    a.get("pension_fund_pct") or 0, True, a.get("withholding_pct") or 0,
                                    stamp_duty="auto" if stamp == "auto" else stamp == "true")
                result["markdown"] = plan.quote_markdown(result, str(a.get("title") or "Quote")[:120],
                                                         str(a.get("currency") or "EUR")[:3].upper())
            else:
                return ToolResult.failure("kind must be one of " + ", ".join(CALC_KINDS))
        except BusinessError as exc:
            return ToolResult.failure(f"business_calc {kind}: {exc}")
        extra = ("\nFor the document: pass `markdown` unchanged to create_document; for an Italian electronic "
                 "invoice use fiscal_files create_invoice.") if kind == "quote" else ""
        return _finish(context, f"business_calc {kind} (computed):\n{to_json(result)}{extra}")
