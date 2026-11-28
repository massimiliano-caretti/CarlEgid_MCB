"""
Model-facing definitions of the finance agent's tools (engine/domains/professional/finance/tools.py): descriptions,
input schemas, the operation catalogues (engine/tools/framework/operations.py) and the MCP behaviour hints.

fin_loan, fin_invest and fin_tax pass `inputs` as keyword arguments to one function per action (tools._call refuses
an unknown name): their catalogues are derived from those functions' signatures (required = no default, the simple
defaults) with a hand-written type and description per argument, so a call is checked against the real function.
Every statement here is checked against the code of engine/domains/professional/finance: change them together.
"""

from __future__ import annotations

import inspect
from typing import Any, Callable

from engine.domains.professional.finance import invest, loans, taxes
from engine.domains.professional.finance.tables import FORFETTARIO_COEFFICIENTS, IMU_DATA
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec, typed_brief_properties

NUMBER = "number"
OFFLINE_COMPUTE = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
DATE = {"type": "string", "format": "date"}


def _plain(value: Any) -> bool:
    return isinstance(value, (bool, int, float)) or (isinstance(value, str) and value != "")


def signature_args(function: Callable, properties: dict[str, dict], fixed: tuple[str, ...] = ()) -> dict:
    """
    The JSON Schema of the keyword arguments tools._call passes to `function`: one property per parameter (except the
    `fixed` ones the tool sets itself), required when it has no default, `default` for a simple default, nothing else
    (tools._call refuses an unknown name). `properties` gives each parameter's type and description.
    """
    schema_properties: dict[str, dict] = {}
    required: list[str] = []
    for name, parameter in inspect.signature(function).parameters.items():
        if name in fixed or parameter.kind not in (parameter.POSITIONAL_OR_KEYWORD, parameter.KEYWORD_ONLY):
            continue
        spec = dict(properties[name])
        if parameter.default is inspect.Parameter.empty:
            required.append(name)
        elif _plain(parameter.default):
            spec["default"] = parameter.default
        schema_properties[name] = spec
    schema: dict[str, Any] = {"type": "object", "properties": schema_properties, "additionalProperties": False}
    if required:
        schema["required"] = required
    return schema


def _num(description: str, **bounds) -> dict:
    return {"type": NUMBER, "description": description, **bounds}


def _int(description: str, **bounds) -> dict:
    return {"type": "integer", "description": description, **bounds}


def _bool(description: str) -> dict:
    return {"type": "boolean", "description": description}


# --------------------------------------------------------------------------- #
# fin_budget
# --------------------------------------------------------------------------- #

BUDGET_ACTIONS = ("summary", "recurring", "anomalies", "movements", "export")
BUDGET_DESCRIPTION = (
    "Household budget from bank files (CBI, camt, MT940, OFX, QIF) or CSV / XLSX exports, computed by CarlEgid's "
    "code: summary (by month and category, top payees), recurring (yearly cost), anomalies (unusual amounts, "
    "duplicates), movements (last 300), export (new CSV). Also date_from / date_to "
    "(YYYY-MM-DD), date_order dmy|mdy.")
# Every action reads the same arguments. The prompt's copy (BUDGET_SCHEMA) is brief and names the date filters in
# the description; the catalogue's copy keeps the detail (the columns an export can map, the date formats) and
# operation_schema merges it back for validation.
_BUDGET_DETAIL = {
    "rules": {"type": "object", "description": "the user's categories, checked before CarlEgid's lists: "
                                               "{category: [words]} (whole words, case-insensitive)",
              "additionalProperties": {"anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "string"}]}},
    "columns": {"type": "object", "additionalProperties": False,
                "description": "column names of an export the automatic mapping does not recognise (given columns "
                               "replace the automatic mapping; date and amount, or debit / credit, are needed)",
                "properties": {key: {"type": "string", "description": text} for key, text in (
                    ("date", "booking date column"), ("amount", "signed amount column"),
                    ("debit", "money-out column"), ("credit", "money-in column"),
                    ("description", "description column"), ("counterparty", "payee / payer column"),
                    ("currency", "currency column"), ("state", "status column (pending rows dropped)"),
                    ("fee", "fee column (subtracted)"), ("bank_category", "the bank's own category column"))}},
    "date_order": {"type": "string", "default": "dmy",
                   "description": "order of day and month in non-ISO dates of a CSV / XLSX export: dmy or mdy "
                                  "(mdy = month first; any other value: dmy)"},
    "date_from": {**DATE, "description": "only movements on or after this date, YYYY-MM-DD"},
    "date_to": {**DATE, "description": "only movements on or before this date, YYYY-MM-DD"},
}
BUDGET_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": list(BUDGET_ACTIONS), "description": "What to compute"},
        "path": {"type": "string", "description": "Bank file or export"},
        "paths": {"type": "array", "items": {"type": "string"}, "description": "More files, merged"},
        "rules": {"type": "object", "description": "{category: [words]}",
                  "additionalProperties": {"type": ["array", "string"], "items": {"type": "string"}}},
        "columns": {"type": "object", "description": "Unrecognised export: {date, amount | debit + credit, "
                                                     "description, counterparty...} -> column",
                    "additionalProperties": {"type": "string"}},
    },
    "required": ["action"],
}
BUDGET_OPERATIONS = {name: OperationSpec(summary, {"type": "object", "properties": _BUDGET_DETAIL}) for name, summary in (
    ("summary", "Totals by month and category, top payees"),
    ("recurring", "Recurring payments and their yearly total"),
    ("anomalies", "Unusual amounts and possible duplicates"),
    ("movements", "The last 300 categorised movements"),
    ("export", "Every categorised movement written as a new CSV in the outputs folder"))}
BUDGET_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                     open_world_hint=False)

# --------------------------------------------------------------------------- #
# fin_loan
# --------------------------------------------------------------------------- #

_LOAN = {
    "principal": _num("loan amount", exclusiveMinimum=0),
    "annual_rate": _num("annual nominal rate (TAN) in percent, e.g. 3.5", minimum=0, maximum=100),
    "years": _num("duration in years (or months / periods)"),
    "months": _num("duration in months (or years / periods)"),
    "periods": _int("number of instalments (or years / months), 1-1200", minimum=1, maximum=1200),
    "method": {"type": "string", "enum": ["french", "italian"],
               "description": "french = constant instalment, italian = constant principal"},
    "frequency": _int("instalments per year (12 = monthly; 0: 12)", minimum=0),
    "paid_instalments": _int("instalments already paid before the repayment", minimum=0),
    "amount": _num("the partial repayment", exclusiveMinimum=0),
    "mode": {"type": "string", "enum": ["reduce_term", "reduce_payment"],
             "description": "keep the instalment and shorten the term, or keep the term and lower the instalment"},
    "penalty_percent": _num("early-repayment penalty, percent of the amount repaid", minimum=0),
    "residual": _num("residual debt moved to the new rate", exclusiveMinimum=0),
    "remaining_months": _num("months left on the loan", exclusiveMinimum=0),
    "current_rate": _num("current annual nominal rate, percent", minimum=0, maximum=100),
    "new_rate": _num("new annual nominal rate, percent", minimum=0, maximum=100),
    "costs": _num("one-off costs of the move", minimum=0),
    "upfront_costs": _num("costs paid at the start (deducted from the amount received)", minimum=0),
    "periodic_costs": _num("costs paid with every instalment", minimum=0),
}
LOAN_OPERATIONS = {
    "schedule": OperationSpec("Amortisation schedule: instalments, interest, totals (first 360 rows shown)",
                              signature_args(loans.schedule, _LOAN)),
    "early_repayment": OperationSpec("A partial repayment after some instalments of a French loan: new term or "
                                     "instalment, interest saved", signature_args(loans.early_repayment, _LOAN)),
    "surroga": OperationSpec("The residual debt at a new rate for the same term: new instalment, interest saved, "
                             "break-even instalment", signature_args(loans.surroga, _LOAN)),
    "taeg": OperationSpec("TAEG / APR with upfront and periodic costs, solved by bisection",
                          signature_args(loans.taeg, _LOAN)),
}
LOAN_DESCRIPTION = (
    "Loans, mortgages, computed; inputs: schedule (principal, annual_rate %, years | months | "
    "periods, method french | italian), early_repayment (+ paid_instalments, amount, mode reduce_term | "
    "reduce_payment), surroga (residual, remaining_months, current_rate, new_rate, costs), taeg (principal, "
    "annual_rate, duration, upfront_costs, periodic_costs).")
LOAN_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": list(LOAN_OPERATIONS), "description": "What to compute"},
        "inputs": {"type": "object", "description": "The action's values"},
        "export": {"type": "boolean", "default": False, "description": "schedule: also a CSV"},
    },
    "required": ["action", "inputs"],
}
LOAN_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                   open_world_hint=False)

# --------------------------------------------------------------------------- #
# fin_invest
# --------------------------------------------------------------------------- #

_LOSS = {"type": "object", "additionalProperties": False, "required": ["year", "amount"],
         "properties": {"year": _int("tax year the loss was realised"),
                        "amount": _num("loss still available (positive)", minimum=0)}}
_INVEST = {
    "flows": {"type": "array", "description": "dated cash flows (money invested negative, money received positive)",
              "minItems": 2, "items": {"type": "object", "required": ["date", "amount"], "properties": {
                  "date": {**DATE, "description": "YYYY-MM-DD"}, "amount": _num("signed amount")}}},
    "initial": _num("lump sum at the start", minimum=0),
    "contribution": _num("amount of each regular contribution", minimum=0),
    "contributions_per_year": _int("contributions per year (0: 12)", minimum=0),
    "gross_return_percent": _num("assumed gross yearly return, percent"),
    "fee_percent": _num("yearly fee (TER / management fee), percent", minimum=0),
    "years": _num("number of years"),
    "entry_fee_percent": _num("entry fee on every amount paid in, percent", minimum=0),
    "amount": _num("the amount at the start date"),
    "index_from": _num("price index at the start (ISTAT FOI / NIC, Eurostat HICP; fin_rates inflation)"),
    "index_to": _num("price index at the end"),
    "inflation_percent": {"type": "array", "items": {"type": NUMBER},
                          "description": "yearly inflation rates in percent, one per year (instead of the indexes)"},
    "nominal_final": _num("nominal value reached at the end (gives the real return)"),
    "start_value": _num("value at the start", exclusiveMinimum=0),
    "end_value": _num("value at the end"),
    "start_date": {**DATE, "description": "start date, YYYY-MM-DD (with end_date instead of years)"},
    "end_date": {**DATE, "description": "end date, YYYY-MM-DD"},
    "year": _int("tax year (it must be in CarlEgid's versioned tables)"),
    "gain": _num("realised gain (negative = a loss to carry forward)"),
    "government_bonds_share": _num("share of the gain from government bonds, 0-1 (or a percent)", minimum=0),
    "losses": {"type": "array", "items": _LOSS, "description": "earlier losses still usable, oldest first"},
    "income_kind": {"type": "string", "enum": ["redditi_diversi", "redditi_di_capitale"],
                    "description": "redditi_diversi (capital gains: losses offset them) or redditi_di_capitale "
                                   "(fund / ETF proceeds: no offset)"},
    "value": _num("value of the financial products at the statement date"),
    "days": _int("days held in the year, clamped to 0-366"),
    "average_balance": _num("average balance of a current account (instead of value)"),
    "abroad": _bool("held abroad (IVAFE)"),
    "company": _bool("the holder is not a natural person"),
}
INVEST_OPERATIONS = {
    "xirr": OperationSpec("Annual rate of dated cash flows (Actual/365, bisection)",
                          signature_args(invest.xirr, _INVEST)),
    "growth": OperationSpec("A lump sum plus contributions at a gross return, with and without the yearly fee",
                            signature_args(invest.growth, _INVEST)),
    "real_value": OperationSpec("An amount in the money of another date from two price indexes or yearly rates",
                                signature_args(invest.real_value, _INVEST)),
    "returns": OperationSpec("Total and annualised (CAGR) return between two values",
                             signature_args(invest.returns, _INVEST)),
    "capital_gains": OperationSpec("Italian tax on a realised gain (26% / 12.5% on government bonds), losses "
                                   "carried forward", signature_args(taxes.capital_gains, _INVEST)),
    "stamp_duty": OperationSpec("Italian stamp duty / IVAFE on financial products or a current account",
                                signature_args(taxes.stamp_duty, _INVEST)),
}
INVEST_DESCRIPTION = (
    "Savings, investments, computed; inputs: xirr (flows [{date, amount}]), growth (initial, "
    "contribution, contributions_per_year, gross_return_percent, fee_percent, years), real_value (amount, index_from "
    "+ index_to | inflation_percent, nominal_final), returns (start_value, end_value, years | start_date + "
    "end_date), capital_gains (year, gain, government_bonds_share, losses [{year, amount}], income_kind), "
    "stamp_duty (year, value | average_balance, days, abroad, company).")
INVEST_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": list(INVEST_OPERATIONS), "description": "What to compute"},
        "inputs": {"type": "object", "description": "The action's values"},
    },
    "required": ["action", "inputs"],
}

# --------------------------------------------------------------------------- #
# fin_tax
# --------------------------------------------------------------------------- #

_TAX = {
    "total_income": _num("total income of the year (reddito complessivo)"),
    "kind": {"type": "string", "enum": ["employee", "pension", "self_employed", "none", ""],
             "description": "which work detraction applies (empty = none)"},
    "deductions": _num("deductible charges (oneri deducibili)", minimum=0),
    "work_days": _int("days of work / pension in the year, clamped to 0-365"),
    "fixed_term": _bool("fixed-term employment"),
    "employment_income": _num("employment income for the employee measures (omitted: total_income)", minimum=0),
    "health_expenses": _num("health expenses (19%, after the franchise)", minimum=0),
    "mortgage_interest": _num("main-home mortgage interest (19%, capped)", minimum=0),
    "expenses_19": _num("other 19% expenses", minimum=0),
    "other_detractions": _num("other detractions, e.g. family ones (not computed here)", minimum=0),
    "children": _int("number of dependent children (a negative number counts as 0)"),
    "disabled_child": _bool("a disabled dependent child"),
    "regional_rate": _num("regional surcharge rate, percent (omitted: not computed)", minimum=0),
    "municipal_rate": _num("municipal surcharge rate, percent (omitted: not computed)", minimum=0),
    "amounts": {"type": "object", "additionalProperties": {"type": NUMBER, "minimum": 0},
                "description": "amount spent per checklist item key, e.g. {health: 1200}; tables lists the keys"},
    "category": {"type": "string", "description": "cadastral category, e.g. A/2, C/6, D/1"},
    "rendita": _num("rendita catastale (cadastral income)", minimum=0),
    "rate": _num("the comune's IMU rate in percent, e.g. 1.06 (omitted: the statutory rate, with a note)",
                 minimum=0),
    "months": _int("months of ownership in the year, clamped to 0-12"),
    "share": _num("ownership share, percent", minimum=0, maximum=100),
    "main_home": _bool("main home (abitazione principale)"),
    "reductions": {"type": "array", "items": {"type": "string", "enum": list(IMU_DATA["reductions"])},
                   "description": "IMU reductions that apply"},
    "reddito_dominicale": _num("agricultural land: reddito dominicale (instead of rendita)", minimum=0),
    "area_value": _num("building land: market value at 1 January (instead of rendita)", minimum=0),
    "members": _int("household members", minimum=1),
    "incomes": _num("household incomes", minimum=0),
    "pension_income": _num("household pension income", minimum=0),
    "rent_paid": _num("rent paid for the main home", minimum=0),
    "main_home_value": _num("IMU value of the main home", minimum=0),
    "main_home_mortgage": _num("residual mortgage on the main home", minimum=0),
    "other_property_value": _num("IMU value of the other properties", minimum=0),
    "other_property_mortgage": _num("residual mortgages on the other properties", minimum=0),
    "movable_assets": _num("movable assets (deposits, investments)", minimum=0),
    "government_bonds": _num("government bonds among the movable assets", minimum=0),
    "disabled_members": _int("disabled household members (a negative number counts as 0)"),
    "minor_children_working_parents": _bool("minor children and both parents working"),
    "child_under_3": _bool("a child under 3 (with minor_children_working_parents)"),
    "figurative_yield_rate": _num("figurative yield rate of the movable assets, percent (omitted: not added)",
                                  minimum=0),
    "revenue": _num("revenue of the year", minimum=0),
    "activity": {"type": "string", "enum": [*FORFETTARIO_COEFFICIENTS, ""],
                 "description": "activity group of the profitability coefficient (or coefficient; empty: give "
                                "coefficient)"},
    "coefficient": _num("profitability coefficient, 0-1 or percent (instead of activity)", minimum=0),
    "contributions_paid": _num("social security contributions paid in the year", minimum=0),
    "startup": _bool("new activity with the 5% start-up rate"),
    "employee_income": _num("employee / pension income of the previous year (eligibility check)", minimum=0),
}
_YEAR = ("year",)
_EMPLOYMENT_INCOME = {**_TAX, "employment_income": _num("household employment income", minimum=0)}
TAX_OPERATIONS = {
    "tables": OperationSpec("The rules, years and legal sources of the versioned tables (no inputs)",
                            {"type": "object", "properties": {}, "additionalProperties": False}),
    "irpef": OperationSpec("IRPEF estimate: brackets, detractions, optional regional / municipal surcharges",
                           signature_args(taxes.irpef_estimate, _TAX, _YEAR)),
    "checklist": OperationSpec("730 / Redditi PF checklist of deductions and detractions, with amounts computed",
                               signature_args(taxes.checklist, _TAX, _YEAR)),
    "imu": OperationSpec("IMU of one property for the year", signature_args(taxes.imu, _TAX, _YEAR)),
    "isee": OperationSpec("Simplified ISEE estimate of a household",
                          signature_args(taxes.isee_estimate, _EMPLOYMENT_INCOME, _YEAR)),
    "forfettario": OperationSpec("Regime forfettario: taxable income and flat tax, limits checked",
                                 signature_args(taxes.forfettario, _TAX, _YEAR)),
}
TAX_DESCRIPTION = (
    "Italian household taxes from VERSIONED tables (a year not in them is refused): tables (rules, years, "
    "sources); inputs of irpef (total_income, kind employee | pension | self_employed | none, deductions, "
    "health_expenses, mortgage_interest, expenses_19, children, regional_rate, municipal_rate...), checklist "
    "(amounts {item: spent}), imu (category, rendita, rate %, months, share, main_home, reductions), isee (members, "
    "children, incomes, assets...), forfettario (revenue, activity | coefficient, contributions_paid, startup).")
TAX_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": list(TAX_OPERATIONS), "description": "What to compute"},
        "year": _int("Tax year (all but tables)"),
        "return_year": _int("Or the 730 / Redditi year (tax year + 1)"),
        "inputs": {"type": "object", "description": "The action's values"},
    },
    "required": ["action"],
}

# --------------------------------------------------------------------------- #
# fin_ledger, fin_rates
# --------------------------------------------------------------------------- #

LEDGER_DESCRIPTION = (
    "Account balances of an accounting book: hledger / ledger, beancount, GnuCash (SQLite, XML). Read only.")
LEDGER_SCHEMA = {
    "type": "object",
    "properties": {"action": {"type": "string", "enum": ["balances"], "description": "balances"},
                   "path": {"type": "string", "description": "The book"}},
    "required": ["action", "path"],
}
_MONTH = {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}$"}
# The prompt's copy (RATES_SCHEMA) holds the action and the arguments' names, types and short descriptions (the
# owner, 2026-10-15); each action's arguments are declared here in full (operation_schema merges them back for
# validation)
RATES_OPERATIONS = {
    "fx": OperationSpec("ECB euro reference rates of a currency on a date or in a period (1 EUR = rate; a day "
                        "without a fixing: the last one before it)", {"type": "object", "properties": {
                            "currency": {"type": "string", "minLength": 3,
                                         "description": "3-letter ISO code, e.g. USD (spaces around it are ignored)"},
                            "date": {**DATE, "description": "the day (or the first day of the period), YYYY-MM-DD"},
                            "date_to": {**DATE, "description": "last day of the period, YYYY-MM-DD"}},
                            "required": ["currency", "date"]}),
    "inflation": OperationSpec("The Eurostat HICP index of Italy between two months (for fin_invest real_value)",
                               {"type": "object", "properties": {
                                   "month_from": {**_MONTH, "description": "first month, YYYY-MM"},
                                   "month_to": {**_MONTH, "description": "last month, YYYY-MM"}},
                                "required": ["month_from", "month_to"]}),
}
RATES_DESCRIPTION = (
    "Public statistics online (anonymous; declared first): fx (currency, date YYYY-MM-DD, date_to: ECB euro "
    "reference rates, 1 EUR = rate), inflation (month_from, month_to YYYY-MM: Eurostat HICP index of Italy, for "
    "fin_invest real_value).")
RATES_SCHEMA = {"type": "object", "required": ["action"], "properties": {
    "action": {"type": "string", "enum": list(RATES_OPERATIONS), "description": "fx or inflation"},
    **typed_brief_properties({**RATES_OPERATIONS["fx"].args["properties"],
                              **RATES_OPERATIONS["inflation"].args["properties"]}, {
        "currency": "fx: ISO code", "date": "fx: YYYY-MM-DD", "date_to": "fx: YYYY-MM-DD",
        "month_from": "inflation: YYYY-MM", "month_to": "inflation: YYYY-MM"})}}
RATES_ANNOTATIONS = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True)
