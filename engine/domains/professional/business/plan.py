"""
Business-plan arithmetic, pure functions (no I/O): every value the Business agent reports comes from here.

  break_even       units and revenue to cover the fixed costs (unit prices, or a variable-cost share of revenue),
                   with a target profit and the margin of safety of an expected volume
  margin           price, cost, margin % and markup % from any two of them (+ the price with VAT, a discount check)
  unit_economics   CAC, customer lifetime, LTV, LTV / CAC, CAC payback from ARPU, gross margin and churn
  market_size      TAM / SAM / SOM, top-down (customers x yearly value, filters) and bottom-up (reach x conversion)
  npv_irr          NPV, IRR (bisection on the sign change), simple and discounted payback of a cash-flow series
  quote            a quote: lines, discounts, pension-fund surcharge, VAT per rate, stamp duty, withholding, totals
  projection       a monthly plan: revenue streams with growth and seasonality, variable and fixed costs, EBITDA,
                   investments, loans (French amortisation), income tax at a given rate, collection / payment
                   delays, cash balance; yearly totals, break-even month, lowest cash and the funding need

Amounts are net of VAT unless said; the currency is whatever the user's figures are in.
"""

from __future__ import annotations

import math
from datetime import date

from engine.domains.professional.business import BusinessError, money, number, ratio

MAX_MONTHS = 120
MAX_ITEMS = 200
STAMP_DUTY = 2.00                 # imposta di bollo on an invoice / quote whose amounts without VAT exceed the threshold
STAMP_DUTY_THRESHOLD = 77.47      # (DPR 642/1972, tariff art. 13): the documents above it carry the 2.00 EUR stamp


def _positive(value, what: str, allow_zero: bool = True) -> float:
    result = number(value, what)
    if result < 0 or (not allow_zero and result == 0):
        raise BusinessError(f"{what} must be {'zero or more' if allow_zero else 'more than zero'}")
    return result


def _pct(value, what: str, default: float | None = None, low: float = 0.0, high: float = 100.0) -> float:
    if value is None or value == "":
        if default is None:
            raise BusinessError(f"{what}: missing")
        return default
    result = number(value, what)
    if not low <= result <= high:
        raise BusinessError(f"{what} must be between {low:g} and {high:g} %")
    return result


def _items(values, what: str) -> list:
    if values is None:
        return []
    if not isinstance(values, list):
        raise BusinessError(f"{what} must be a list")
    if len(values) > MAX_ITEMS:
        raise BusinessError(f"{what}: at most {MAX_ITEMS} entries")
    return values


# --------------------------------------------------------------------------- #
# Break-even, margins, unit economics
# --------------------------------------------------------------------------- #

def break_even(fixed_costs, price=None, variable_cost=None, variable_cost_pct=None, target_profit=0,
               expected_units=None, expected_revenue=None) -> dict:
    """Break-even in units (price and unit variable cost) or in revenue only (variable costs as a % of revenue)."""
    fixed = _positive(fixed_costs, "fixed_costs")
    target = _positive(target_profit or 0, "target_profit")
    if price is not None and price != "":
        unit_price = _positive(price, "price", allow_zero=False)
        unit_cost = _positive(variable_cost if variable_cost not in (None, "") else 0, "variable_cost")
        contribution = unit_price - unit_cost
        if contribution <= 0:
            raise BusinessError("the price does not cover the unit variable cost: there is no break-even point")
        units = (fixed + target) / contribution
        result = {
            "contribution_margin_per_unit": money(contribution),
            "contribution_margin_ratio_pct": round(contribution / unit_price * 100, 2),
            "break_even_units": round(units, 2),
            "break_even_units_whole": math.ceil(units - 1e-9),
            "break_even_revenue": money(units * unit_price),
            "formula": "units = (fixed costs + target profit) / (price - unit variable cost)",
        }
        if expected_units not in (None, ""):
            expected = _positive(expected_units, "expected_units")
            result["expected_profit"] = money(expected * contribution - fixed)
            result["margin_of_safety_pct"] = round((expected - units) / expected * 100, 2) if expected else None
        return result
    share = _pct(variable_cost_pct, "variable_cost_pct (or give price and variable_cost)", high=99.999)
    ratio_cm = 1 - share / 100
    revenue = (fixed + target) / ratio_cm
    result = {
        "contribution_margin_ratio_pct": round(ratio_cm * 100, 2),
        "break_even_revenue": money(revenue),
        "formula": "revenue = (fixed costs + target profit) / (1 - variable costs %)",
    }
    if expected_revenue not in (None, ""):
        expected = _positive(expected_revenue, "expected_revenue")
        result["expected_profit"] = money(expected * ratio_cm - fixed)
        result["margin_of_safety_pct"] = round((expected - revenue) / expected * 100, 2) if expected else None
    return result


def margin(cost=None, price=None, margin_pct=None, markup_pct=None, vat_rate=None, discount_pct=None) -> dict:
    """Any two of cost / price / margin % (on the price) / markup % (on the cost) give the others."""
    given = {k: v for k, v in (("cost", cost), ("price", price), ("margin_pct", margin_pct),
                               ("markup_pct", markup_pct)) if v not in (None, "")}
    if len(given) < 2:
        raise BusinessError("give two of cost, price, margin_pct, markup_pct")
    unit_cost = _positive(cost, "cost") if "cost" in given else None
    unit_price = _positive(price, "price") if "price" in given else None
    if unit_cost is not None and unit_price is None:
        if "margin_pct" in given:
            m = _pct(margin_pct, "margin_pct", high=99.999)
            unit_price = unit_cost / (1 - m / 100)
        else:
            unit_price = unit_cost * (1 + _pct(markup_pct, "markup_pct", high=1e6) / 100)
    elif unit_price is not None and unit_cost is None:
        if "margin_pct" in given:
            unit_cost = unit_price * (1 - _pct(margin_pct, "margin_pct", low=-1e6) / 100)
        else:
            unit_cost = unit_price / (1 + _pct(markup_pct, "markup_pct", high=1e6) / 100)
    elif unit_cost is None and unit_price is None:
        raise BusinessError("margin % and markup % alone do not give a price: add the cost or the price")
    if not unit_price:
        raise BusinessError("the price must be more than zero")
    profit = unit_price - unit_cost
    result = {"cost": money(unit_cost), "price": money(unit_price), "unit_profit": money(profit),
              "margin_pct": round(profit / unit_price * 100, 2),
              "markup_pct": round(profit / unit_cost * 100, 2) if unit_cost else None,
              "note": "margin = profit / price; markup = profit / cost"}
    if vat_rate not in (None, ""):
        rate = _pct(vat_rate, "vat_rate")
        result["vat_rate_pct"] = rate
        result["price_with_vat"] = money(unit_price * (1 + rate / 100))
    if discount_pct not in (None, ""):
        discount = _pct(discount_pct, "discount_pct")
        discounted = unit_price * (1 - discount / 100)
        result["discounted_price"] = money(discounted)
        result["margin_after_discount_pct"] = round((discounted - unit_cost) / discounted * 100, 2) if discounted else None
        result["extra_volume_to_keep_profit_pct"] = (round((profit / (discounted - unit_cost) - 1) * 100, 2)
                                                     if discounted > unit_cost else None)
    return result


def unit_economics(arpu_month, gross_margin_pct, churn_pct_month, cac=None, marketing_spend=None,
                   new_customers=None) -> dict:
    """LTV = ARPU x gross margin / churn (monthly); CAC from the spend and the new customers when not given."""
    arpu = _positive(arpu_month, "arpu_month", allow_zero=False)
    gm = _pct(gross_margin_pct, "gross_margin_pct") / 100
    churn = _pct(churn_pct_month, "churn_pct_month", low=0.0001) / 100
    if cac in (None, ""):
        if marketing_spend in (None, "") or new_customers in (None, ""):
            raise BusinessError("give cac, or marketing_spend and new_customers")
        customers = _positive(new_customers, "new_customers", allow_zero=False)
        cac_value = _positive(marketing_spend, "marketing_spend") / customers
    else:
        cac_value = _positive(cac, "cac")
    monthly_margin = arpu * gm
    ltv = monthly_margin / churn
    return {"cac": money(cac_value), "customer_lifetime_months": round(1 / churn, 2),
            "monthly_gross_margin_per_customer": money(monthly_margin), "ltv": money(ltv),
            "ltv_to_cac": ratio(ltv, cac_value, 2), "cac_payback_months": ratio(cac_value, monthly_margin, 2),
            "formula": "LTV = ARPU x gross margin / monthly churn; payback = CAC / (ARPU x gross margin)"}


# --------------------------------------------------------------------------- #
# Market sizing
# --------------------------------------------------------------------------- #

def market_size(customers=None, yearly_value=None, filters=None, share_pct=None, reachable=None,
                conversion_pct=None, purchases_per_year=1, price=None, source="") -> dict:
    """
    Top-down: customers (the whole market) x yearly_value = TAM; the filters [{name, pct}] narrow it to the SAM;
    share_pct of the SAM = SOM. Bottom-up: reachable x conversion % x purchases_per_year x price = SOM.
    """
    result: dict = {"steps": []}
    if customers not in (None, ""):
        total = _positive(customers, "customers")
        value = _positive(yearly_value, "yearly_value")
        tam = total * value
        result["tam"] = money(tam)
        result["steps"].append(f"TAM = {total:,.0f} customers x {value:,.2f} per year = {tam:,.2f}")
        sam_customers = total
        for index, item in enumerate(_items(filters, "filters")):
            if not isinstance(item, dict):
                raise BusinessError("filters: [{name, pct}]")
            pct = _pct(item.get("pct"), f"filters[{index}].pct")
            before = sam_customers
            sam_customers *= pct / 100
            result["steps"].append(f"{item.get('name') or f'filter {index + 1}'}: {before:,.0f} x {pct:g}% = "
                                   f"{sam_customers:,.0f}")
        result["sam_customers"] = round(sam_customers)
        result["sam"] = money(sam_customers * value)
        result["steps"].append(f"SAM = {sam_customers:,.0f} x {value:,.2f} = {sam_customers * value:,.2f}")
        if share_pct not in (None, ""):
            share = _pct(share_pct, "share_pct")
            result["som_customers"] = round(sam_customers * share / 100)
            result["som"] = money(sam_customers * value * share / 100)
            result["steps"].append(f"SOM = SAM x {share:g}% = {result['som']:,.2f}")
    if reachable not in (None, ""):
        reach = _positive(reachable, "reachable")
        conversion = _pct(conversion_pct, "conversion_pct")
        frequency = _positive(purchases_per_year if purchases_per_year not in (None, "") else 1, "purchases_per_year")
        unit = _positive(price, "price")
        buyers = reach * conversion / 100
        bottom_up = buyers * frequency * unit
        result["bottom_up_customers"] = round(buyers)
        result["bottom_up_som"] = money(bottom_up)
        result["steps"].append(f"bottom-up SOM = {reach:,.0f} reached x {conversion:g}% x {frequency:g} purchases x "
                               f"{unit:,.2f} = {bottom_up:,.2f}")
    if len(result) == 1:
        raise BusinessError("give customers and yearly_value (top-down) or reachable, conversion_pct and price "
                            "(bottom-up)")
    if source:
        result["source"] = str(source)[:300]
    return result


# --------------------------------------------------------------------------- #
# NPV / IRR / payback
# --------------------------------------------------------------------------- #

def _npv(rate: float, flows: list[float]) -> float:
    return sum(flow / (1 + rate) ** period for period, flow in enumerate(flows))


def irr(flows: list[float]) -> float | None:
    """The rate where NPV = 0 (bisection between -99.99 % and 1e6 %), None without a sign change."""
    if not any(f > 0 for f in flows) or not any(f < 0 for f in flows):
        return None
    low, high = -0.9999, 1.0
    while _npv(high, flows) * _npv(low, flows) > 0 and high < 1e4:
        high *= 2
    if _npv(high, flows) * _npv(low, flows) > 0:
        return None
    for _ in range(200):
        middle = (low + high) / 2
        if _npv(low, flows) * _npv(middle, flows) <= 0:
            high = middle
        else:
            low = middle
        if high - low < 1e-12:
            break
    return (low + high) / 2


def _payback(flows: list[float]) -> float | None:
    cumulative = 0.0
    for period, flow in enumerate(flows):
        before = cumulative
        cumulative += flow
        if period and before < 0 <= cumulative:
            return round(period - 1 + (-before / flow if flow else 0), 2)
    return None


def npv_irr(cash_flows, rate_pct) -> dict:
    """cash_flows[0] is period 0 (usually the investment, negative); rate_pct is per period."""
    flows = [number(v, f"cash_flows[{i}]") for i, v in enumerate(_items(cash_flows, "cash_flows"))]
    if len(flows) < 2:
        raise BusinessError("cash_flows needs at least two periods")
    rate = _pct(rate_pct, "rate_pct", low=-99, high=1000) / 100
    found = irr(flows)
    discounted = [flow / (1 + rate) ** period for period, flow in enumerate(flows)]
    return {"npv": money(_npv(rate, flows)), "irr_pct": round(found * 100, 4) if found is not None else None,
            "payback_periods": _payback(flows), "discounted_payback_periods": _payback(discounted),
            "periods": len(flows) - 1, "rate_pct": rate * 100,
            "note": "IRR: none when the flows never change sign; payback: none when the investment is never recovered"}


# --------------------------------------------------------------------------- #
# Quote
# --------------------------------------------------------------------------- #

def quote(lines, discount_pct=0, vat_rate=22, pension_fund_pct=0, pension_fund_vat=True, withholding_pct=0,
          withholding_on_fund=False, stamp_duty="auto") -> dict:
    """
    A quote (or the totals of an invoice before it is written by fiscal_files): lines {description, quantity,
    unit_price, discount_pct, vat_rate}, then a global discount, the pension-fund surcharge (rivalsa / cassa) on the
    taxable, VAT per rate, the 2.00 stamp duty when the amounts without VAT exceed 77.47 ("auto"), the withholding.
    """
    rows, taxable_by_rate = [], {}
    default_rate = _pct(vat_rate, "vat_rate")
    for index, line in enumerate(_items(lines, "lines")):
        if not isinstance(line, dict):
            raise BusinessError("lines: [{description, quantity, unit_price, discount_pct, vat_rate}]")
        quantity = number(line.get("quantity", 1) if line.get("quantity") not in (None, "") else 1,
                          f"lines[{index}].quantity")
        unit = number(line.get("unit_price"), f"lines[{index}].unit_price")
        discount = _pct(line.get("discount_pct"), f"lines[{index}].discount_pct", default=0)
        rate = _pct(line.get("vat_rate"), f"lines[{index}].vat_rate", default=default_rate)
        amount = money(quantity * unit * (1 - discount / 100))
        rows.append({"description": str(line.get("description") or f"line {index + 1}")[:300], "quantity": quantity,
                     "unit_price": unit, "discount_pct": discount, "vat_rate": rate, "amount": amount})
    if not rows:
        raise BusinessError("a quote needs at least one line")
    global_discount = _pct(discount_pct, "discount_pct", default=0)
    subtotal = money(sum(r["amount"] for r in rows))
    for row in rows:
        taxable_by_rate[row["vat_rate"]] = taxable_by_rate.get(row["vat_rate"], 0.0) + row["amount"]
    factor = 1 - global_discount / 100
    taxable_by_rate = {rate: money(value * factor) for rate, value in taxable_by_rate.items()}
    discount_amount = money(subtotal - sum(taxable_by_rate.values()))
    taxable = money(sum(taxable_by_rate.values()))
    fund_rate = _pct(pension_fund_pct, "pension_fund_pct", default=0)
    fund = money(taxable * fund_rate / 100)
    if fund and pension_fund_vat:
        main_rate = max(taxable_by_rate, key=lambda r: taxable_by_rate[r])
        taxable_by_rate[main_rate] = money(taxable_by_rate[main_rate] + fund)
    vat_by_rate = {rate: money(value * rate / 100) for rate, value in taxable_by_rate.items()}
    vat = money(sum(vat_by_rate.values()))
    no_vat = money(sum(v for r, v in taxable_by_rate.items() if r == 0) + (fund if fund and not pension_fund_vat else 0))
    if stamp_duty == "auto":
        stamp = STAMP_DUTY if no_vat > STAMP_DUTY_THRESHOLD else 0.0
    else:
        stamp = STAMP_DUTY if stamp_duty in (True, "true", "yes", 1) else 0.0
    total = money(taxable + fund + vat + stamp)
    withholding_rate = _pct(withholding_pct, "withholding_pct", default=0)
    withholding = money((taxable + (fund if withholding_on_fund else 0)) * withholding_rate / 100)
    return {
        "lines": rows, "subtotal": subtotal, "discount": discount_amount, "taxable": taxable, "pension_fund": fund,
        "vat_by_rate": [{"rate": rate, "taxable": taxable_by_rate[rate], "vat": vat_by_rate[rate]}
                        for rate in sorted(taxable_by_rate)],
        "vat": vat, "stamp_duty": stamp, "total": total, "withholding": withholding,
        "net_to_pay": money(total - withholding),
        "notes": ([f"stamp duty {STAMP_DUTY:.2f}: amounts without VAT above {STAMP_DUTY_THRESHOLD}"] if stamp else []),
    }


def quote_markdown(result: dict, title: str = "Quote", currency: str = "EUR") -> str:
    """The quote as a Markdown table (what create_document turns into DOCX / PDF), every figure from quote()."""
    lines = [f"# {title}", "", "| Description | Qty | Unit price | Discount | VAT | Amount |", "|---|---:|---:|---:|---:|---:|"]
    for row in result["lines"]:
        lines.append(f"| {row['description']} | {row['quantity']:g} | {row['unit_price']:,.2f} | "
                     f"{row['discount_pct']:g}% | {row['vat_rate']:g}% | {row['amount']:,.2f} |")
    lines.append("")
    summary = [("Subtotal", result["subtotal"])]
    if result["discount"]:
        summary.append(("Discount", -result["discount"]))
    summary.append(("Taxable", result["taxable"]))
    if result["pension_fund"]:
        summary.append(("Pension fund", result["pension_fund"]))
    for item in result["vat_by_rate"]:
        summary.append((f"VAT {item['rate']:g}% on {item['taxable']:,.2f}", item["vat"]))
    if result["stamp_duty"]:
        summary.append(("Stamp duty", result["stamp_duty"]))
    summary.append((f"**Total ({currency})**", result["total"]))
    if result["withholding"]:
        summary.append(("Withholding", -result["withholding"]))
        summary.append(("**Net to pay**", result["net_to_pay"]))
    lines += ["| | |", "|---|---:|", *[f"| {label} | {value:,.2f} |" for label, value in summary]]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# Monthly projection
# --------------------------------------------------------------------------- #

def _start(text) -> date:
    raw = str(text or "").strip()
    if not raw:
        today = date.today()
        return date(today.year + (today.month == 12), today.month % 12 + 1, 1)
    try:
        year, month = (int(part) for part in raw[:7].split("-"))
        return date(year, month, 1)
    except ValueError as exc:
        raise BusinessError(f"start {text!r}: use YYYY-MM") from exc


def _label(start: date, offset: int) -> str:
    month = start.month - 1 + offset
    return f"{start.year + month // 12:04d}-{month % 12 + 1:02d}"


def _month(value, what: str, months: int, default: int = 1) -> int:
    result = int(number(value, what, default=default)) if value not in (None, "") else default
    if not 1 <= result <= months:
        raise BusinessError(f"{what} must be between 1 and {months}")
    return result


def _delay(days, what: str) -> int:
    value = _positive(days or 0, what)
    if value > 365:
        raise BusinessError(f"{what}: at most 365 days")
    return int(round(value / 30))


def loan_schedule(amount: float, annual_rate_pct: float, months: int) -> tuple[float, list[tuple[float, float]]]:
    """French amortisation: the constant payment and (interest, principal) of every month."""
    rate = annual_rate_pct / 1200
    payment = amount / months if not rate else amount * rate / (1 - (1 + rate) ** -months)
    balance, rows = amount, []
    for index in range(months):
        interest = balance * rate
        principal = payment - interest if index < months - 1 else balance
        balance -= principal
        rows.append((interest, principal))
    return payment, rows


def projection(spec: dict) -> dict:
    """
    spec = {months, start "YYYY-MM", starting_cash, revenue {start, growth_pct} | streams [{name, units, price,
    growth_pct, unit_cost, start_month, seasonality [12 factors]}], variable_cost_pct, fixed_costs [{name, monthly,
    start_month, increase_pct_year}], investments [{name, amount, month}], loans [{name, amount, month, rate_pct,
    months}], tax_pct, collection_days, payment_days}. growth_pct is per month, compounded.
    """
    if not isinstance(spec, dict):
        raise BusinessError("the plan must be an object")
    months = int(number(spec.get("months", 36), "months"))
    if not 1 <= months <= MAX_MONTHS:
        raise BusinessError(f"months must be between 1 and {MAX_MONTHS}")
    start = _start(spec.get("start"))
    revenue = [0.0] * months
    unit_costs = [0.0] * months
    streams = _items(spec.get("streams"), "streams")
    if not streams and isinstance(spec.get("revenue"), dict):
        base = spec["revenue"]
        streams = [{"name": "revenue", "units": 1, "price": base.get("start", 0), "growth_pct": base.get("growth_pct", 0),
                    "seasonality": base.get("seasonality")}]
    if not streams:
        raise BusinessError("give revenue {start, growth_pct} or streams [{name, units, price, growth_pct}]")
    for index, stream in enumerate(streams):
        if not isinstance(stream, dict):
            raise BusinessError("streams: [{name, units, price, growth_pct, unit_cost, start_month}]")
        units = _positive(stream.get("units", 1) if stream.get("units") not in (None, "") else 1,
                          f"streams[{index}].units")
        price = _positive(stream.get("price"), f"streams[{index}].price")
        growth = _pct(stream.get("growth_pct"), f"streams[{index}].growth_pct", default=0, low=-100, high=1000) / 100
        unit_cost = _positive(stream.get("unit_cost") or 0, f"streams[{index}].unit_cost")
        first = _month(stream.get("start_month"), f"streams[{index}].start_month", months)
        season = stream.get("seasonality")
        if season not in (None, "", []):
            season = [number(v, f"streams[{index}].seasonality") for v in _items(season, "seasonality")]
            if len(season) != 12 or any(v < 0 for v in season):
                raise BusinessError("seasonality: 12 factors (January first), zero or more, 1 = an average month")
        for month in range(first - 1, months):
            volume = units * (1 + growth) ** (month - first + 1)
            if season:
                volume *= season[(start.month - 1 + month) % 12]
            revenue[month] += volume * price
            unit_costs[month] += volume * unit_cost
    share = _pct(spec.get("variable_cost_pct"), "variable_cost_pct", default=0) / 100
    variable = [unit_costs[m] + revenue[m] * share for m in range(months)]
    fixed = [0.0] * months
    for index, cost in enumerate(_items(spec.get("fixed_costs"), "fixed_costs")):
        if not isinstance(cost, dict):
            raise BusinessError("fixed_costs: [{name, monthly, start_month, increase_pct_year}]")
        monthly = _positive(cost.get("monthly"), f"fixed_costs[{index}].monthly")
        first = _month(cost.get("start_month"), f"fixed_costs[{index}].start_month", months)
        increase = _pct(cost.get("increase_pct_year"), f"fixed_costs[{index}].increase_pct_year", default=0,
                        low=-100, high=1000) / 100
        for month in range(first - 1, months):
            fixed[month] += monthly * (1 + increase) ** ((month - first + 1) // 12)
    invest = [0.0] * months
    for index, item in enumerate(_items(spec.get("investments"), "investments")):
        if not isinstance(item, dict):
            raise BusinessError("investments: [{name, amount, month}]")
        invest[_month(item.get("month"), f"investments[{index}].month", months) - 1] += \
            _positive(item.get("amount"), f"investments[{index}].amount")
    loan_in, interest, principal = [0.0] * months, [0.0] * months, [0.0] * months
    loans_out = []
    for index, loan in enumerate(_items(spec.get("loans"), "loans")):
        if not isinstance(loan, dict):
            raise BusinessError("loans: [{name, amount, month, rate_pct, months}]")
        amount = _positive(loan.get("amount"), f"loans[{index}].amount", allow_zero=False)
        first = _month(loan.get("month"), f"loans[{index}].month", months)
        term = int(_positive(loan.get("months"), f"loans[{index}].months", allow_zero=False))
        if term > 600:
            raise BusinessError(f"loans[{index}].months: at most 600")
        rate = _pct(loan.get("rate_pct"), f"loans[{index}].rate_pct", default=0, high=100)
        payment, schedule = loan_schedule(amount, rate, term)
        loan_in[first - 1] += amount
        for offset, (paid_interest, paid_principal) in enumerate(schedule):
            month = first + offset                                  # the first instalment the month after
            if month < months:
                interest[month] += paid_interest
                principal[month] += paid_principal
        loans_out.append({"name": str(loan.get("name") or f"loan {index + 1}"), "amount": money(amount),
                          "monthly_payment": money(payment), "total_interest": money(sum(r[0] for r in schedule))})
    tax_rate = _pct(spec.get("tax_pct"), "tax_pct", default=0) / 100
    collect = _delay(spec.get("collection_days"), "collection_days")
    pay = _delay(spec.get("payment_days"), "payment_days")
    cash = number(spec.get("starting_cash") or 0, "starting_cash")
    rows, year_profit, tax_due = [], 0.0, [0.0] * months
    for month in range(months):
        ebitda = revenue[month] - variable[month] - fixed[month]
        ebt = ebitda - interest[month]
        year_profit += ebt
        if (start.month - 1 + month) % 12 == 11 or month == months - 1:     # December (or the last month)
            tax_due[month] = max(year_profit, 0.0) * tax_rate
            year_profit = 0.0
    cumulative_ebt = 0.0
    for month in range(months):
        cash_in = (revenue[month - collect] if month >= collect else 0.0) + loan_in[month]
        cash_out = ((variable[month - pay] if month >= pay else 0.0) + fixed[month] + invest[month] + interest[month]
                    + principal[month] + tax_due[month])
        cash += cash_in - cash_out
        ebitda = revenue[month] - variable[month] - fixed[month]
        cumulative_ebt += ebitda - interest[month]
        rows.append({"month": month + 1, "period": _label(start, month), "revenue": money(revenue[month]),
                     "variable_costs": money(variable[month]), "gross_margin": money(revenue[month] - variable[month]),
                     "fixed_costs": money(fixed[month]), "ebitda": money(ebitda), "interest": money(interest[month]),
                     "income_tax": money(tax_due[month]), "investments": money(invest[month]),
                     "loan_in": money(loan_in[month]), "loan_principal": money(principal[month]),
                     "cash_in": money(cash_in), "cash_out": money(cash_out), "net_cash_flow": money(cash_in - cash_out),
                     "cash_balance": money(cash), "cumulative_profit_before_tax": money(cumulative_ebt)})
    years: dict[str, dict] = {}
    for row in rows:
        year = years.setdefault(row["period"][:4], {"revenue": 0.0, "gross_margin": 0.0, "fixed_costs": 0.0,
                                                    "ebitda": 0.0, "interest": 0.0, "income_tax": 0.0,
                                                    "net_cash_flow": 0.0})
        for key in year:
            year[key] = money(year[key] + row[key])
    lowest = min(rows, key=lambda r: r["cash_balance"])
    first_positive = next((r["period"] for r in rows if r["ebitda"] >= 0 and r["revenue"] > 0), None)
    first_cumulative = next((r["period"] for r in rows if r["cumulative_profit_before_tax"] >= 0 and r["revenue"] > 0),
                            None)
    return {
        "rows": rows, "years": years, "loans": loans_out,
        "summary": {"months": months, "start": _label(start, 0), "total_revenue": money(sum(revenue)),
                    "total_ebitda": money(sum(r["ebitda"] for r in rows)),
                    "first_month_ebitda_positive": first_positive,
                    "break_even_month_cumulative": first_cumulative,
                    "lowest_cash_balance": lowest["cash_balance"], "lowest_cash_month": lowest["period"],
                    "funding_need": money(max(0.0, -lowest["cash_balance"])),
                    "ending_cash": rows[-1]["cash_balance"]},
        "assumptions": {"collection_delay_months": collect, "payment_delay_months": pay,
                        "variable_cost_pct": share * 100, "tax_pct": tax_rate * 100,
                        "note": "amounts net of VAT; income tax at the given rate on the yearly profit before tax, "
                                "paid in the last month of each year; no depreciation (EBITDA, not net profit)"},
    }


PROJECTION_COLUMNS = ("month", "period", "revenue", "variable_costs", "gross_margin", "fixed_costs", "ebitda",
                      "interest", "income_tax", "investments", "loan_in", "loan_principal", "cash_in", "cash_out",
                      "net_cash_flow", "cash_balance", "cumulative_profit_before_tax")
