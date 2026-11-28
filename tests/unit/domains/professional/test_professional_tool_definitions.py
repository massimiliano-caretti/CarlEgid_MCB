"""
Definitions of the professional tools (business, finance, legal: their tools_schemas.py modules): the schemas are the
real contract under strict argument validation. Calls real models make (and the existing tool tests make) must
validate; calls run() refuses anyway are refused by the schema with the expected shape.
"""

from __future__ import annotations

import inspect

import pytest

from engine.domains.professional.business import tools as business
from engine.domains.professional.business.competitor_tool import BusinessCompetitorsTool
from engine.domains.professional.finance import invest, loans, taxes
from engine.domains.professional.finance import tools as finance
from engine.domains.professional.finance import tools_schemas as finance_defs
from engine.domains.professional.legal import tools as legal
from engine.tools.framework.arguments import check_arguments
from engine.tools.framework.operations import operation_keys, operation_specs

TOOLS = (*business.AGENT_TOOLS, BusinessCompetitorsTool, finance.FinBudgetTool, finance.FinLoanTool,
         finance.FinInvestTool, finance.FinTaxTool, finance.FinLedgerTool, finance.FinRatesTool,
         legal.LegalDeadlineTool, legal.LegalSourceTool, legal.LegalContractReviewTool, legal.LegalLetterTool,
         legal.LegalEmploymentTool)


def _check(tool_class, arguments):
    tool = tool_class()
    return check_arguments(arguments, tool.definition().input_schema, strict=True, tool=tool)


def test_every_schema_is_valid_and_every_catalogue_matches_its_enum():
    from jsonschema import Draft202012Validator

    assert len(TOOLS) == 20
    for tool_class in TOOLS:
        tool = tool_class()
        definition = tool.definition()
        Draft202012Validator.check_schema(definition.input_schema)
        assert len(definition.description) <= 1200, tool.name
        assert definition.annotations is not None and definition.annotations.open_world_hint is not None, tool.name
        specs = operation_specs(tool)
        for spec in specs.values():
            Draft202012Validator.check_schema(dict(spec.args))
        if specs:
            key, _ = operation_keys(tool)
            assert list(specs) == definition.input_schema["properties"][key]["enum"], tool.name


@pytest.mark.parametrize("function, fixed", [
    (loans.schedule, ()), (loans.early_repayment, ()), (loans.surroga, ()), (loans.taeg, ()),
    (invest.xirr, ()), (invest.growth, ()), (invest.real_value, ()), (invest.returns, ()),
    (taxes.capital_gains, ()), (taxes.stamp_duty, ()), (taxes.irpef_estimate, ("year",)),
    (taxes.checklist, ("year",)), (taxes.imu, ("year",)), (taxes.isee_estimate, ("year",)),
    (taxes.forfettario, ("year",)),
])
def test_finance_catalogues_follow_the_functions_signatures(function, fixed):
    """Every keyword argument tools._call accepts is declared, and only those (a new one must be described)."""
    specs = {**finance_defs.LOAN_OPERATIONS, **finance_defs.INVEST_OPERATIONS, **finance_defs.TAX_OPERATIONS}
    names = {name for name in inspect.signature(function).parameters if name not in fixed}
    declared = [set(spec.args["properties"]) for spec in specs.values()]
    assert names in declared


@pytest.mark.parametrize("tool_class, arguments", [
    # business
    (business.BusinessCalcTool, {"kind": "quote", "title": "Preventivo 7", "pension_fund_pct": 4,
                                 "withholding_pct": 20,
                                 "lines": [{"description": "Consulenza", "quantity": 10, "unit_price": 80}]}),
    (business.BusinessCalcTool, {"kind": "quote", "stamp_duty": True, "lines": [{"unit_price": "100"}]}),
    (business.BusinessCalcTool, {"kind": "margin", "cost": 10}),
    (business.BusinessCalcTool, {"kind": "break_even", "fixed_costs": "12000", "price": 50, "variable_cost": 20}),
    (business.BusinessCalcTool, {"kind": "market_size", "customers": 1000000, "yearly_value": 120,
                                 "filters": [{"name": "online", "pct": 40}], "share_pct": 2}),
    (business.BusinessCalcTool, {"kind": "npv_irr", "cash_flows": [-1000, 300, 400, 500], "rate_pct": 8}),
    (business.BusinessCalcTool, {"kind": "unit_economics", "arpu_month": 30, "gross_margin_pct": 70,
                                 "churn_pct_month": 3, "marketing_spend": 5000, "new_customers": 50}),
    (business.BusinessPlanTool, {"plan": {"months": 12, "start": "2027-01", "revenue": {"start": 1000,
                                                                                        "growth_pct": 2},
                                          "variable_cost_pct": 30, "fixed_costs": [{"name": "rent",
                                                                                    "monthly": 400}]}}),
    (business.BusinessPlanTool, {"plan": '{"months": 6, "revenue": {"start": 500}}'}),
    (business.BusinessKpiTool, {"path": "ads.csv", "group_by": "campaign", "columns": {"cost": "Spesa"}}),
    (business.BusinessDashboardTool, {"path": "ads.csv", "group_by": "campaign", "metric": "roas"}),
    (business.BusinessCrmTool, {"action": "add_contact", "name": "Mario Rossi", "company": "Rossi Srl"}),
    (business.BusinessCrmTool, {"action": "add_deal", "title": "Sito", "contact": "Rossi", "value": 3000,
                                "stage": "Proposal"}),
    (business.BusinessCrmTool, {"action": "pipeline"}),
    (business.BusinessCrmTool, {"action": "add_followup", "contact": "Rossi", "due": "2026-10-20",
                                "note": "richiamare"}),
    (business.BusinessCrmTool, {"action": "update_contact", "contact": "Rossi", "archived": True}),
    (business.BusinessCrmTool, {"action": "complete_followup", "followup": 3}),
    (business.BusinessCrmTool, {"action": "export", "what": "contacts"}),
    (business.BusinessContentCalendarTool, {"start": "2026-11-02", "weeks": 1, "themes": ["case"],
                                            "channels": [{"name": "LinkedIn", "days": ["tue"]}]}),
    (business.BusinessInvoiceCheckTool, {"path": "IT01234567890_00001.xml"}),
    (business.BusinessStatisticsTool, {"dataset": "demo_pjan", "filters": {"geo": "IT", "sex": "T"}}),
    (business.BusinessStatisticsTool, {"dataset": "demo_pjan", "filters": {"geo": ["IT", "FR"]},
                                       "last_periods": "3"}),
    (BusinessCompetitorsTool, {"subject": "Bakery Rossi", "competitors": ["Forno Bianchi"],
                               "features": ["price per kg"],
                               "cells": [{"entity": "Forno Bianchi", "feature": "price per kg", "value": "4.20 EUR",
                                          "source": "https://example.com"}]}),
    (BusinessCompetitorsTool, {"subject": "CarlEgid", "competitors": "LangChain", "include_carlegid_facts": True}),
    # finance
    (finance.FinBudgetTool, {"action": "summary", "path": "bank.csv"}),
    (finance.FinBudgetTool, {"action": "export", "paths": "a.csv", "rules": {"pets": ["vet", "zoo"],
                                                                            "home": "ikea"},
                             "columns": {"date": "Quando", "amount": "Quanto", "description": "Cosa"}}),
    (finance.FinLoanTool, {"action": "schedule", "export": True,
                           "inputs": {"principal": 100000, "annual_rate": 3, "years": 20}}),
    (finance.FinLoanTool, {"action": "early_repayment", "inputs": '{"principal": 150000, "annual_rate": 3.5, '
                                                                  '"years": 25, "paid_instalments": 60, '
                                                                  '"amount": 20000}'}),
    (finance.FinLoanTool, {"action": "taeg", "inputs": {"principal": 10000, "annual_rate": 7, "months": "48",
                                                        "upfront_costs": 300}}),
    (finance.FinInvestTool, {"action": "capital_gains", "inputs": {"year": 2025, "gain": 1000}}),
    (finance.FinInvestTool, {"action": "xirr", "inputs": {"flows": [{"date": "2021-01-01", "amount": -1000},
                                                                    {"date": "2022-01-01", "amount": 1100}]}}),
    (finance.FinInvestTool, {"action": "real_value", "inputs": {"amount": 1000, "inflation_percent": [5.7, 1.0]}}),
    (finance.FinTaxTool, {"action": "irpef", "inputs": {"total_income": 30000}}),
    (finance.FinTaxTool, {"action": "irpef", "year": 2025, "inputs": {"total_income": 35000, "kind": "employee",
                                                                      "regional_rate": 1.73}}),
    (finance.FinTaxTool, {"action": "checklist", "return_year": 2026}),
    (finance.FinTaxTool, {"action": "imu", "year": 2025, "inputs": '{"category": "A/2", "rendita": 1000, '
                                                                   '"rate": 1.06}'}),
    (finance.FinTaxTool, {"action": "isee", "year": 2025, "inputs": {"members": 3, "employment_income": 30000}}),
    (finance.FinTaxTool, {"action": "tables"}),
    (finance.FinLedgerTool, {"action": "balances", "path": "books.journal"}),
    (finance.FinRatesTool, {"action": "fx", "currency": "GBP", "date": "2026-10-10"}),
    (finance.FinRatesTool, {"action": "inflation", "month_from": "2025-01", "month_to": "2026-01"}),
    # legal
    (legal.LegalDeadlineTool, {"start": "2026-08-10", "amount": 40, "matter": "lavoro"}),
    (legal.LegalDeadlineTool, {"start": "20/07/2026", "amount": "30", "unit": "Days", "direction": "before"}),
    (legal.LegalSourceTool, {"source": "normattiva", "act": "codice civile", "article": "1453"}),
    (legal.LegalSourceTool, {"source": "eurlex", "eu_kind": "regulation", "year": 2016, "number": 679}),
    (legal.LegalSourceTool, {"source": "local", "paths": ["a.xml", "b.xml"], "date": "2021-05-05"}),
    (legal.LegalContractReviewTool, {"path": "lease.docx", "contract_type": "rent_4_4"}),
    (legal.LegalLetterTool, {"kind": "messa_in_mora", "fields": {"mittente": "Mario", "importo": "1.200",
                                                                 "termine_giorni": 15}}),
    (legal.LegalLetterTool, {"kind": "gdpr_accesso", "fields": {"mittente": "Ann"}, "language": "en"}),
    (legal.LegalEmploymentTool, {"action": "tfr", "years": [{"year": 2024, "pay": 27000}]}),
    (legal.LegalEmploymentTool, {"action": "notice", "received": "2026-10-11", "level": "4", "seniority_years": 6,
                                 "monthly_pay": 2600,
                                 "table": [{"level": "4", "min_years": 0, "max_years": 5, "days": 15},
                                           {"level": "4", "min_years": 5, "days": 20}]}),
])
def test_real_calls_validate(tool_class, arguments):
    check = _check(tool_class, arguments)
    assert not check.violations, (tool_class.name, check.violations)


@pytest.mark.parametrize("tool_class, arguments", [
    # values run() clamps, reads as its default or ignores: the schema must not refuse them
    (business.BusinessCrmTool, {"action": "due", "days": 0}),                         # 0 -> 7
    (business.BusinessCrmTool, {"action": "due", "days": -3}),                        # max(0, days)
    (business.BusinessContentCalendarTool, {"start": "2026-11-02", "weeks": 0,        # 0 -> 4
                                            "channels": [{"name": "LinkedIn"}]}),
    (business.BusinessStatisticsTool, {"dataset": "demo_pjan", "last_periods": 0}),   # 0 = every period
    (business.BusinessPlanTool, {"plan": {"start": "2027-3", "revenue": {"start": 500}}}),
    (business.BusinessPlanTool, {"plan": {"start": "", "revenue": {"start": 500}}}),  # empty: next month
    (business.BusinessCalcTool, {"kind": "quote", "stamp_duty": False, "lines": [{"unit_price": 100}]}),
    (finance.FinBudgetTool, {"action": "summary", "path": "bank.csv", "date_order": "ymd"}),
    (finance.FinLoanTool, {"action": "schedule", "inputs": {"principal": 10000, "annual_rate": 3, "periods": 12,
                                                            "frequency": 0}}),
    (finance.FinInvestTool, {"action": "growth", "inputs": {"contribution": 100, "contributions_per_year": 0,
                                                            "gross_return_percent": 5, "years": 2}}),
    (finance.FinInvestTool, {"action": "stamp_duty", "inputs": {"year": 2025, "value": 10000, "days": 400}}),
    (finance.FinTaxTool, {"action": "irpef", "year": 2025, "inputs": {"total_income": 30000, "work_days": 366,
                                                                      "kind": ""}}),
    (finance.FinTaxTool, {"action": "isee", "year": 2025, "inputs": {"members": 3, "children": -1,
                                                                     "disabled_members": -1}}),
    (finance.FinTaxTool, {"action": "imu", "year": 2025, "inputs": {"category": "A/2", "rendita": 1000,
                                                                    "rate": 1.06, "months": 13}}),
    (finance.FinTaxTool, {"action": "forfettario", "year": 2025, "inputs": {"revenue": 50000, "activity": "",
                                                                            "coefficient": 0.78}}),
    (finance.FinRatesTool, {"action": "fx", "currency": " USD", "date": "2025-01-02"}),
    (legal.LegalSourceTool, {"source": "eurlex", "eu_kind": "regolamento", "year": 2016, "number": 679}),
    (legal.LegalSourceTool, {"source": "eurlex", "eu_kind": "R", "year": 2016, "number": 679}),
    (legal.LegalLetterTool, {"kind": "gdpr_accesso", "language": "english"}),          # starts with en
    (legal.LegalEmploymentTool, {"action": "tfr", "years": [{"year": 2024, "pay": 27000, "months": 0}]}),
    (legal.LegalEmploymentTool, {"action": "notice", "received": "2026-10-11", "months": 2, "days": -1,
                                 "divisor": 0}),                                       # 0 -> 26
])
def test_values_the_code_clamps_or_defaults_validate(tool_class, arguments):
    check = _check(tool_class, arguments)
    assert not check.violations, (tool_class.name, check.violations)


@pytest.mark.parametrize("tool_class, arguments, fragment", [
    (business.BusinessCalcTool, {"kind": "quote", "stamp_duty": "maybe", "lines": [{"unit_price": 1}]},
     "stamp_duty"),
    (business.BusinessContentCalendarTool, {"start": "2026-11-02", "weeks": 105, "channels": [{"name": "x"}]},
     "weeks"),
    (business.BusinessStatisticsTool, {"dataset": "demo_pjan", "last_periods": 51}, "last_periods"),
    (legal.LegalEmploymentTool, {"action": "notice", "received": "2026-10-11", "days": 5, "divisor": -1},
     "divisor"),
    (legal.LegalLetterTool, {"kind": "diffida", "format": "pdf"}, "format"),
    (finance.FinLoanTool, {"action": "schedule", "inputs": {"principal": 1000, "annual_rate": 3, "periods": 12,
                                                            "frequency": -1}}, "frequency"),
    (finance.FinTaxTool, {"action": "irpef", "year": 2025, "inputs": {"total_income": 1, "kind": "student"}},
     "kind"),
])
def test_values_the_code_refuses_stay_refused(tool_class, arguments, fragment):
    check = _check(tool_class, arguments)
    assert check.violations and fragment in " ".join(check.violations), check.violations


def test_quote_honours_stamp_duty_false():
    import asyncio
    from types import SimpleNamespace

    tool = business.BusinessCalcTool()
    context = SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(
        agent=SimpleNamespace(max_tool_output_chars=100000))))
    lines = [{"unit_price": 100, "vat_rate": 0}]                       # no VAT: auto would add the stamp duty
    off = asyncio.run(tool.run({"kind": "quote", "stamp_duty": False, "lines": lines}, context))
    auto = asyncio.run(tool.run({"kind": "quote", "lines": lines}, context))
    assert '"stamp_duty": 0.0' in off.output and '"stamp_duty": 2.0' in auto.output


@pytest.mark.parametrize("tool_class, arguments, fragment", [
    (business.BusinessCalcTool, {"kind": "npv_irr", "cash_flows": [-1000, 500]}, "rate_pct"),
    (business.BusinessCalcTool, {"kind": "quote"}, "lines"),
    (business.BusinessCrmTool, {"action": "add_followup", "contact": "Rossi"}, "due"),
    (business.BusinessCrmTool, {"action": "add_deal", "title": "x", "stage": "closed"}, "stage"),
    (business.BusinessKpiTool, {"path": "a.csv", "columns": {"spend": "Cost"}}, "spend"),
    (finance.FinLoanTool, {"action": "schedule", "inputs": {"principal": 1000, "rate": 3, "years": 2}}, "rate"),
    (finance.FinLoanTool, {"action": "surroga", "inputs": {"residual": 1000}}, "remaining_months"),
    (finance.FinTaxTool, {"action": "imu", "year": 2025, "inputs": {"rendita": 900, "reductions": ["half"]}},
     "reductions"),
    (finance.FinRatesTool, {"action": "fx", "currency": "GBP"}, "date"),
    (legal.LegalEmploymentTool, {"action": "notice", "days": 15}, "received"),
    (legal.LegalSourceTool, {"source": "local"}, "paths"),
    (legal.LegalLetterTool, {"kind": "diffida", "fields": {"sender": "Mario"}}, "sender"),
])
def test_calls_run_refuses_are_refused_with_the_expected_shape(tool_class, arguments, fragment):
    check = _check(tool_class, arguments)
    assert check.violations and fragment in " ".join(check.violations), check.violations
