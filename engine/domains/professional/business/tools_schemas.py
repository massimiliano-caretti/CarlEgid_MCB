"""
Model-facing definitions of the business agent's tools (engine/domains/professional/business/tools.py and
competitor_tool.py): descriptions, input schemas, the flat operation catalogues of business_calc (kind) and
business_crm (action) (engine/tools/framework/operations.py) and the MCP behaviour hints. Every statement here is
checked against the code of engine/domains/professional/business (plan.py, kpi.py, crm.py, content.py, eurostat.py,
competitors.py): change them together.
"""

from __future__ import annotations

from engine.domains.professional.business.crm import STAGES
from engine.domains.professional.business.kpi import FIELDS
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec, typed_brief_properties

OFFLINE_COMPUTE = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
NEW_FILES = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                            open_world_hint=False)
OUTPUTS = "the chat's outputs folder (new files, never over an existing one)"
DATE = {"type": "string", "format": "date"}


def _num(description: str, **extra) -> dict:
    return {"type": "number", "description": description, **extra}


def _pct(description: str, **extra) -> dict:
    return {"type": "number", "description": f"{description}, percent", "minimum": 0, "maximum": 100, **extra}


def _text(description: str, **extra) -> dict:
    return {"type": "string", "description": description, **extra}


def _flat(properties: dict, names: tuple[str, ...], required: tuple[str, ...] = (), **overrides) -> dict:
    """The args of one flat operation: the named first-level properties (an override replaces one) and its required."""
    chosen = {name: overrides.get(name, properties[name]) for name in names}
    return {"type": "object", "properties": chosen, **({"required": list(required)} if required else {})}


# --------------------------------------------------------------------------- #
# business_calc
# --------------------------------------------------------------------------- #

CALC_PROPERTIES = {
    "kind": {"type": "string", "enum": ["break_even", "margin", "unit_economics", "market_size", "npv_irr", "quote"],
             "description": "the calculation (see the description)"},
    "fixed_costs": _num("break_even: fixed costs of the period", minimum=0),
    "price": _num("unit selling price net of VAT (break_even, margin) or price per purchase (market_size)",
                  minimum=0),
    "variable_cost": _num("break_even: variable cost per unit", minimum=0),
    "variable_cost_pct": _num("break_even: variable costs as a percent of revenue (instead of price + "
                              "variable_cost)", minimum=0, exclusiveMaximum=100),
    "target_profit": _num("break_even: profit to reach on top of the fixed costs", minimum=0),
    "expected_units": _num("break_even: expected volume in units (margin of safety)", minimum=0),
    "expected_revenue": _num("break_even with variable_cost_pct: expected revenue (margin of safety)", minimum=0),
    "cost": _num("margin: unit cost", minimum=0),
    "margin_pct": _num("margin: margin on the price, percent"),
    "markup_pct": _num("margin: markup on the cost, percent"),
    "vat_rate": _pct("VAT rate (margin: adds the price with VAT; quote: rate of the lines without their own)"),
    "discount_pct": _pct("discount (margin: the discounted price check; quote: global discount on the lines)"),
    "arpu_month": _num("unit_economics: average revenue per customer per month", exclusiveMinimum=0),
    "gross_margin_pct": _pct("unit_economics: gross margin"),
    "churn_pct_month": _num("unit_economics: monthly churn, percent", exclusiveMinimum=0, maximum=100),
    "cac": _num("unit_economics: customer acquisition cost (or marketing_spend + new_customers)", minimum=0),
    "marketing_spend": _num("unit_economics: marketing spend of the period", minimum=0),
    "new_customers": _num("unit_economics: new customers of the same period", exclusiveMinimum=0),
    "customers": _num("market_size top-down: customers of the whole market", minimum=0),
    "yearly_value": _num("market_size top-down: yearly spend per customer", minimum=0),
    "filters": {"type": "array", "description": "market_size: filters narrowing the TAM to the SAM, in order",
                "items": {"type": "object", "required": ["pct"], "properties": {
                    "name": _text("what the filter keeps, e.g. 'in Lombardy'"),
                    "pct": _pct("share kept")}}},
    "share_pct": _pct("market_size: share of the SAM obtainable (SOM)"),
    "reachable": _num("market_size bottom-up: people reached", minimum=0),
    "conversion_pct": _pct("market_size bottom-up: conversion"),
    "purchases_per_year": _num("market_size bottom-up: purchases per buyer per year", minimum=0),
    "source": _text("market_size: where the figures come from (repeated in the result)"),
    "cash_flows": {"type": "array", "items": {"type": "number"}, "minItems": 2,
                   "description": "npv_irr: cash flows per period, the first one at period 0 (usually negative)"},
    "rate_pct": _num("npv_irr: discount rate per period, percent", minimum=-99, maximum=1000),
    "lines": {"type": "array", "description": "quote: the lines (at most 200)", "minItems": 1, "items": {
        "type": "object", "required": ["unit_price"], "properties": {
            "description": _text("what is sold"),
            "quantity": _num("quantity", default=1),
            "unit_price": _num("unit price net of VAT"),
            "discount_pct": _pct("line discount", default=0),
            "vat_rate": _pct("VAT rate of the line (omitted: the quote's vat_rate)")}}},
    "pension_fund_pct": _pct("quote: pension-fund surcharge (rivalsa / cassa) on the taxable"),
    "withholding_pct": _pct("quote: withholding tax on the taxable"),
    "stamp_duty": {"type": ["string", "boolean"], "enum": ["auto", "true", "false", True, False],
                   "description": "quote: the 2.00 stamp duty; auto = when the amounts without VAT exceed 77.47"},
    "title": _text("quote: title of the Markdown document"),
    "currency": _text("quote: currency code shown in the totals"),
}
_QUOTE = {
    "vat_rate": _pct("VAT rate of the lines without their own", default=22),
    "discount_pct": _pct("global discount on the lines", default=0),
    "stamp_duty": {**CALC_PROPERTIES["stamp_duty"], "default": "auto"},
    "title": _text("title of the Markdown document", default="Quote"),
    "currency": _text("currency code shown in the totals", default="EUR"),
    "pension_fund_pct": {**CALC_PROPERTIES["pension_fund_pct"], "default": 0},
    "withholding_pct": {**CALC_PROPERTIES["withholding_pct"], "default": 0},
}
CALC_OPERATIONS = {
    "break_even": OperationSpec(
        "Break-even units and revenue (price + variable_cost, or variable_cost_pct), margin of safety",
        _flat(CALC_PROPERTIES, ("fixed_costs", "price", "variable_cost", "variable_cost_pct", "target_profit",
                                "expected_units", "expected_revenue"), ("fixed_costs",))),
    "margin": OperationSpec(
        "Price, cost, margin % and markup % from any two of them; price with VAT, discount check",
        _flat(CALC_PROPERTIES, ("cost", "price", "margin_pct", "markup_pct", "vat_rate", "discount_pct"))),
    "unit_economics": OperationSpec(
        "CAC, customer lifetime, LTV, LTV / CAC, CAC payback",
        _flat(CALC_PROPERTIES, ("arpu_month", "gross_margin_pct", "churn_pct_month", "cac", "marketing_spend",
                                "new_customers"), ("arpu_month", "gross_margin_pct", "churn_pct_month"))),
    "market_size": OperationSpec(
        "TAM / SAM / SOM top-down (customers x yearly_value, filters, share_pct) and / or bottom-up (reachable x "
        "conversion_pct x purchases_per_year x price)",
        _flat(CALC_PROPERTIES, ("customers", "yearly_value", "filters", "share_pct", "reachable", "conversion_pct",
                                "purchases_per_year", "price", "source"),
              purchases_per_year={**CALC_PROPERTIES["purchases_per_year"], "default": 1})),
    "npv_irr": OperationSpec("NPV, IRR (bisection), simple and discounted payback of a cash-flow series",
                             _flat(CALC_PROPERTIES, ("cash_flows", "rate_pct"), ("cash_flows", "rate_pct"))),
    "quote": OperationSpec(
        "Quote totals: line and global discounts, pension fund, VAT per rate, stamp duty, withholding, net to pay; "
        "plus the Markdown table for create_document",
        _flat(CALC_PROPERTIES, ("lines", "discount_pct", "vat_rate", "pension_fund_pct", "withholding_pct",
                                "stamp_duty", "title", "currency"), ("lines",), **_QUOTE)),
}
# The prompt's copy holds the discriminator and every argument's name, type and a short description (the owner,
# 2026-10-15: argument names visible to small local models); the catalogue above declares them with their bounds
# (find_tools 'business_calc <kind>') and operation_schema merges them back, so a call is validated against its
# kind's full schema.
CALC_SCHEMA = {"type": "object", "required": ["kind"],
               "properties": {"kind": {**CALC_PROPERTIES["kind"], "description": "Calculation"},
                              **typed_brief_properties(CALC_PROPERTIES, {
                                  "fixed_costs": "break_even", "price": "Unit price net of VAT",
                                  "variable_cost": "break_even, per unit", "variable_cost_pct": "break_even, %",
                                  "target_profit": "break_even", "expected_units": "break_even",
                                  "expected_revenue": "break_even", "cost": "margin: unit cost",
                                  "margin_pct": "margin", "markup_pct": "margin", "vat_rate": "VAT %",
                                  "discount_pct": "Discount %", "arpu_month": "unit_economics",
                                  "gross_margin_pct": "unit_economics", "churn_pct_month": "unit_economics",
                                  "cac": "unit_economics", "marketing_spend": "unit_economics",
                                  "new_customers": "unit_economics", "customers": "market_size",
                                  "yearly_value": "market_size",
                                  "filters": ("market_size", {"name": "Kept", "pct": "%"}),
                                  "share_pct": "market_size", "reachable": "market_size",
                                  "conversion_pct": "market_size", "purchases_per_year": "market_size",
                                  "source": "market_size", "cash_flows": "npv_irr, from period 0",
                                  "rate_pct": "npv_irr",
                                  "lines": ("Quote lines", {"description": "Item", "quantity": "Quantity",
                                                            "unit_price": "Net of VAT", "discount_pct": "%",
                                                            "vat_rate": "%"}),
                                  "pension_fund_pct": "quote", "withholding_pct": "quote", "stamp_duty": "quote: auto|true|false",
                                  "title": "quote", "currency": "quote"})}}
CALC_DESCRIPTION = (
    "Business calculator, computed by CarlEgid's code (amounts net of VAT); each argument names its kind: "
    "break_even (fixed_costs, price + variable_cost | variable_cost_pct); margin (two of cost, price, margin_pct, "
    "markup_pct; vat_rate, discount_pct); unit_economics (cac | marketing_spend + new_customers); market_size "
    "(top-down customers x yearly_value, or bottom-up reachable x conversion_pct x purchases_per_year x price); "
    "npv_irr; quote (lines, discount_pct, vat_rate: a Markdown table for create_document). Detail: find_tools "
    "'business_calc <kind>'.")


# --------------------------------------------------------------------------- #
# business_plan
# --------------------------------------------------------------------------- #

# Compact on purpose (the prompt carries it every turn): the plan declares its structured keys (each list its
# required ones) and names the plain numbers in its description; bounds are not repeated: plan.projection refuses a
# value out of range, or a missing required one, naming the field and the range.
PLAN_DESCRIPTION = (
    "Monthly business-plan projection computed by CarlEgid's code (EBITDA, loans, tax, cash; net of VAT, no "
    "depreciation) written as CSV + XLSX in the outputs folder, with break-even months and funding need. Months "
    "count from 1; growth_pct is monthly, compounded; seasonality: 12 factors from January, 1 = average.")
PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "plan": {"type": "object", "description": "Assumptions (revenue or streams needed); also starting_cash, "
                                                  "variable_cost_pct, tax_pct (on yearly profit), collection_days, "
                                                  "payment_days (0-365)", "properties": {
            "months": {"type": "integer", "default": 36, "description": "Length, 1-120"},
            "start": _text("First month YYYY-MM (empty: next)"),
            "revenue": {"type": "object", "description": "One line: {start, growth_pct, seasonality}",
                        "properties": {"start": _num("First month's revenue")}},
            "streams": {"type": "array", "description": "[{name, units, price, growth_pct, unit_cost, start_month, "
                                                        "seasonality}]",
                        "items": {"type": "object", "required": ["price"],
                                  "properties": {"price": _num("Unit price")}}},
            "fixed_costs": {"type": "array", "description": "[{name, monthly, start_month, increase_pct_year}]",
                            "items": {"type": "object", "required": ["monthly"],
                                      "properties": {"monthly": _num("Per month")}}},
            "investments": {"type": "array", "description": "[{name, amount, month}]",
                            "items": {"type": "object", "required": ["amount"],
                                      "properties": {"amount": _num("Amount")}}},
            "loans": {"type": "array", "description": "[{name, amount, month, rate_pct (annual), months (term, "
                                                      "1-600)}]; paid from the month after",
                      "items": {"type": "object", "required": ["amount", "months"],
                                "properties": {"amount": _num("Amount"), "months": _num("Term")}}},
        }},
        "name": _text("File name", default="business_plan"),
    },
    "required": ["plan"],
}

# --------------------------------------------------------------------------- #
# KPIs and dashboard
# --------------------------------------------------------------------------- #

KPI_PROPERTIES = {
    "path": _text("CSV, TSV, Excel or ODS export"),
    "columns": {"type": "object", "description": "Field -> column, for unrecognised ones",
                "propertyNames": {"pattern": f"^({'|'.join(FIELDS)})$"}, "additionalProperties": {"type": "string"}},
    "group_by": _text("month|campaign|channel|a column; omitted: totals"),
    "sheet": _text("Sheet"),
}
KPI_DESCRIPTION = (
    "KPIs of a shop / ads / analytics export (Shopify, Google Ads, Meta Ads, GA4, any table) computed by CarlEgid's "
    "code: totals and groups with CTR, CPC, CPM, CPA, ROAS, AOV, conversion rate, repeat customers. Writes nothing.")
KPI_SCHEMA = {"type": "object", "properties": KPI_PROPERTIES, "required": ["path"]}
DASHBOARD_DESCRIPTION = (
    "business_kpi's figures as an offline HTML dashboard (tiles, bar chart per group, table) + a CSV of the groups, "
    "in the outputs folder.")
DASHBOARD_SCHEMA = {
    "type": "object",
    "properties": {**KPI_PROPERTIES,
                   "title": _text("Title"),
                   "metric": _text("Chart measure, e.g. roas")},
    "required": ["path"],
}

# --------------------------------------------------------------------------- #
# CRM
# --------------------------------------------------------------------------- #

CRM_PROPERTIES = {
    "action": {"type": "string", "enum": ["add_contact", "update_contact", "find", "add_deal", "update_deal",
                                          "pipeline", "add_followup", "complete_followup", "due", "export"],
               "description": "what to do (see the description)"},
    "name": _text("contact name (add_contact; update_contact: the contact when contact is omitted)"),
    "company": _text("contact's company"),
    "email": _text("contact's e-mail"),
    "phone": _text("contact's phone"),
    "tags": {"type": "array", "items": {"type": "string"}, "description": "contact tags (update_contact adds them)"},
    "notes": _text("notes (update_contact / update_deal append them)"),
    "archived": {"type": "boolean", "description": "update_contact: true archives the contact, false restores it; "
                                                   "find: include archived contacts"},
    "contact": _text("a contact's id or name"),
    "deal": _text("a deal's id or title"),
    "followup": _text("a follow-up's id"),
    "title": _text("deal title (add_deal; update_deal: the deal when deal is omitted, else its new title)"),
    "value": _num("deal value"),
    "currency": _text("deal currency, 3 letters"),
    "stage": {"type": "string", "enum": list(STAGES), "description": "deal stage"},
    "probability": _num("win probability, percent (omitted: the stage's usual one)", minimum=0, maximum=100),
    "expected_close": {**DATE, "description": "expected closing date, YYYY-MM-DD"},
    "due": {**DATE, "description": "follow-up date, YYYY-MM-DD"},
    "note": _text("what the follow-up is about"),
    "query": _text("find: text searched in name, company, e-mail, phone, notes, tags (omitted: every contact)"),
    "days": {"type": "integer", "description": "due: days ahead (0 or omitted: 7; a negative number counts as 0)"},
    "what": {"type": "string", "enum": ["contacts", "deals", "followups"], "description": "export: which table"},
}
_CONTACT = ("name", "company", "email", "phone", "tags", "notes")
CRM_OPERATIONS = {
    "add_contact": OperationSpec("A new contact", _flat(CRM_PROPERTIES, _CONTACT, ("name",))),
    "update_contact": OperationSpec("Change a contact's fields, add tags / notes, archive or restore it",
                                    _flat(CRM_PROPERTIES, ("contact", *_CONTACT, "archived"))),
    "find": OperationSpec("Contacts matching a text, with their deals", _flat(CRM_PROPERTIES, ("query", "archived"))),
    "add_deal": OperationSpec("A new deal", _flat(
        CRM_PROPERTIES, ("title", "contact", "value", "currency", "stage", "probability", "expected_close", "notes"),
        ("title",), currency={**CRM_PROPERTIES["currency"], "default": "EUR"},
        stage={**CRM_PROPERTIES["stage"], "default": "lead"})),
    "update_deal": OperationSpec("Change a deal (a stage change is kept in its history)", _flat(
        CRM_PROPERTIES, ("deal", "title", "stage", "value", "probability", "expected_close", "notes"))),
    "pipeline": OperationSpec("Count, value and weighted value per stage, win rate", _flat(CRM_PROPERTIES, ())),
    "add_followup": OperationSpec("A follow-up of a contact or a deal on a date",
                                  _flat(CRM_PROPERTIES, ("contact", "deal", "due", "note"), ("due", "note"))),
    "complete_followup": OperationSpec("Mark a follow-up done", _flat(CRM_PROPERTIES, ("followup",), ("followup",))),
    "due": OperationSpec("Open follow-ups overdue or due in the next days", _flat(
        CRM_PROPERTIES, ("days",), days={**CRM_PROPERTIES["days"], "default": 7})),
    "export": OperationSpec("One table as a new CSV in the outputs folder", _flat(
        CRM_PROPERTIES, ("what",), what={**CRM_PROPERTIES["what"], "default": "contacts"})),
}
# The prompt's copy holds the action and the arguments' names, types and short descriptions (as CALC_SCHEMA):
# find_tools 'business_crm <action>' for the detail
CRM_SCHEMA = {"type": "object", "required": ["action"],
              "properties": {"action": {**CRM_PROPERTIES["action"], "description": "What to do"},
                             **typed_brief_properties(CRM_PROPERTIES, {
                                 "name": "Contact name", "company": "Company", "email": "E-mail", "phone": "Phone",
                                 "tags": "Tags", "notes": "Notes", "archived": "Archive / include archived",
                                 "contact": "Contact id or name", "deal": "Deal id or title",
                                 "followup": "Follow-up id", "title": "Deal title", "value": "Deal value",
                                 "currency": "Deal currency", "stage": "Deal stage", "probability": "Win %",
                                 "expected_close": "YYYY-MM-DD", "due": "Follow-up date", "note": "Follow-up text",
                                 "query": "find: text", "days": "due: days ahead", "what": "export: table"})}}
CRM_DESCRIPTION = (
    "CRM-lite kept on this computer: contacts (archived true / false: nothing is deleted), deals (stage "
    "lead|qualified|proposal|negotiation|won|lost), follow-ups of a contact | deal; pipeline per stage; due "
    "follow-ups; export (what contacts|deals|followups -> CSV). Dates YYYY-MM-DD. Each action's arguments: "
    "find_tools 'business_crm <action>'.")
CRM_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False,
                                  open_world_hint=False)

# --------------------------------------------------------------------------- #
# Content calendar, invoice check, statistics
# --------------------------------------------------------------------------- #

# A channel without a name, no channel or an event without a valid date are refused by content.build
CALENDAR_DESCRIPTION = (
    "A content calendar (channels x weekdays x weeks, themes rotated, events replacing their day's theme) as CSV + "
    ".ics in the outputs folder, copy and visuals left empty. Max 2000 posts.")
CALENDAR_SCHEMA = {
    "type": "object",
    "properties": {
        "start": _text("First day YYYY-MM-DD"),
        "weeks": {"type": "integer", "maximum": 104, "default": 4, "description": "0: 4"},
        "channels": {"type": "array", "description": "Channels", "items": {"type": "object", "properties": {
            "name": _text("e.g. Instagram"),
            "days": {"type": "array", "items": {"type": "string"}, "default": ["mon"], "description": "mon..sun"},
            "time": _text("HH:MM", default="09:00"), "format": _text("e.g. reel", default="post")}}},
        "themes": {"type": "array", "items": {"type": "string"}, "description": "Rotated"},
        "events": {"type": "array", "description": "Fixed dates {date, title, channel (omitted: all)}",
                   "items": {"type": "object", "properties": {"date": _text("YYYY-MM-DD")}}},
        "name": _text("File name", default="content_calendar"),
    },
    "required": ["start", "channels"],
}
INVOICE_DESCRIPTION = (
    "Checks a FatturaPA invoice (.xml or .xml.p7m): mandatory fields, totals, codes, then the official XSD "
    "(offline, needs lxml). Read only.")
INVOICE_SCHEMA = {"type": "object",
                  "properties": {"path": _text("The invoice"), "xsd": _text("Another XSD (omitted: official)")},
                  "required": ["path"]}
STATISTICS_DESCRIPTION = (
    "Eurostat public statistics for market sizing (online): dataset demo_pjan (population), demo_r_pjanaggr3 "
    "(regional), nama_10_gdp (GDP), isoc_ec_ibuy (online buying), tour_occ_nim (tourism)... Max 500 rows.")
STATISTICS_SCHEMA = {
    "type": "object",
    "properties": {
        "dataset": _text("Dataset code"),
        "filters": {"type": "object", "description": "Dimension -> code(s), e.g. geo: IT",
                    "additionalProperties": {"type": ["string", "array"], "items": {"type": "string"}}},
        "last_periods": {"type": "integer", "maximum": 50, "description": "Last N periods (0: all)"},
    },
    "required": ["dataset"],
}
STATISTICS_ANNOTATIONS = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True)

# --------------------------------------------------------------------------- #
# Competitors (competitor_tool.py)
# --------------------------------------------------------------------------- #

# The limits (20 competitors, 60 features) and a cell without entity, feature or value are refused by
# competitors.py naming the field
COMPETITORS_DESCRIPTION = (
    "A competitor table + report (.md, .csv in the outputs folder) from values you READ (fetch_webpage, files). "
    "Cells without a source are left out and listed; missing ones read 'not found'; no score added.")
COMPETITORS_SCHEMA = {
    "type": "object",
    "properties": {
        "subject": _text("User's business or product"),
        "competitors": {"type": "array", "items": {"type": "string"}, "description": "Names, at most 20"},
        "features": {"type": "array", "items": {"type": "string"}, "description": "Table rows, at most 60"},
        "cells": {"type": "array", "description": "Values read", "items": {
            "type": "object", "properties": {
                "entity": _text("Subject or competitor"), "feature": _text("One of features"),
                "value": _text("Value"), "source": _text("Link or file read")}}},
        "include_carlegid_facts": {"type": "boolean", "default": False,
                                   "description": "CarlEgid's own facts"},
        "name": _text("File name", default="competitors"),
    },
    "required": ["subject", "competitors"],
}

