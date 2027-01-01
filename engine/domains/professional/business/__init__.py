"""
Small business and freelance work: the computations of the "business" domain agent
(engine/domains/professional/business/agent.py, tools in engine/domains/professional/business/tools.py).

  plan.py      break-even, prices and margins, unit economics (CAC, LTV, payback), market sizing (TAM / SAM / SOM),
               NPV / IRR, quotes, monthly projections (revenue, costs, EBITDA, cash flow with collection delays,
               investments and loans)
  kpi.py       KPI tables from shop / ads / analytics exports (CSV, Excel, ODS): detection of the source, totals,
               CTR, CPC, CPM, conversion rate, CPA, ROAS, AOV, repeat customers, grouped by month or by a column;
               an offline HTML dashboard
  crm.py       CRM-lite kept on this computer: contacts, deals with stages, follow-ups (archived, never deleted)
  content.py   a content calendar (channels x weekdays x themes) as CSV and iCalendar
  eurostat.py  public statistics from the Eurostat API (JSON-stat), declared online use
  competitors.py  competitor tables: sourced cells only, 'not found' when missing, no ratings; CarlEgid's own
               facts computed from its code (tool business_competitors in competitor_tool.py)

Italian electronic invoices are written and checked by engine/formats/fiscal (fiscal_files create_invoice, the XSD check of
engine/formats/fiscal/schema.py); regime forfettario and personal taxes belong to the Personal Finance agent.
Every number is computed here, never by the model.
"""

from __future__ import annotations

import math
import re

NOTICE = "Computed by CarlEgid from the figures given: a business estimate, not tax or legal advice."


class BusinessError(ValueError):
    """Input that cannot be computed (the message says why)."""


_NUMBER_CLEAN = re.compile(r"[\s  '€$£¥%]|EUR|USD|GBP|CHF", re.IGNORECASE)


def number(value, what: str = "value", default: float | None = None) -> float:
    """
    A number from a cell or an argument: 1234.5, "1.234,56 €", "€1,234.56", "12%", "(300)" (negative), "-". Raises
    BusinessError when the text is not a number (default returned for an empty value when given).
    """
    if isinstance(value, bool):
        raise BusinessError(f"{what}: {value!r} is not a number")
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise BusinessError(f"{what}: {value!r} is not a finite number")
        return float(value)
    text = str(value if value is not None else "").strip()
    if text in ("", "-", "--", "n/a", "N/A"):
        if default is not None:
            return default
        raise BusinessError(f"{what}: missing")
    negative = text.startswith("(") and text.endswith(")")
    text = _NUMBER_CLEAN.sub("", text.strip("()"))
    if text.count(",") and text.count("."):
        # the last separator is the decimal one: 1.234,56 (Italian) or 1,234.56 (English)
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif text.count(",") == 1 and len(text.split(",")[1]) != 3:
        text = text.replace(",", ".")                       # 12,5 -> 12.5 (but 1,234 stays a thousand)
    elif text.count(","):
        text = text.replace(",", "")
    elif text.count(".") > 1 or re.fullmatch(r"-?[1-9]\d{0,2}\.\d{3}", text):
        text = text.replace(".", "")                        # 1.234.567, and the Italian 1.500 / € 2.300 (thousands)
    try:
        result = float(text)
    except ValueError as exc:
        if default is not None and not text:
            return default
        raise BusinessError(f"{what}: {value!r} is not a number") from exc
    if not math.isfinite(result):
        raise BusinessError(f"{what}: {value!r} is not a finite number")
    return -result if negative else result


def money(value: float) -> float:
    """Rounded to cents (half away from zero, as invoices do)."""
    return float(math.copysign(math.floor(abs(value) * 100 + 0.5 + 1e-9) / 100, value)) if value else 0.0


def ratio(numerator: float, denominator: float, places: int = 4) -> float | None:
    """numerator / denominator, None when the denominator is zero (never a made-up value)."""
    if not denominator:
        return None
    return round(numerator / denominator, places)
