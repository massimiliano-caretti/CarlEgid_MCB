"""
Savings and investments: returns on dated cash flows, the long-run cost of fees, inflation-adjusted values.

  xirr          the annual rate r with sum(c_k (1 + r)^-(d_k - d_0)/365) = 0 (Actual/365, as spreadsheets' XIRR);
                bisection on a bracket with a sign change, checked by the NPV at r
  growth        a lump sum plus regular contributions at a gross yearly return, with and without a yearly fee
                (TER / management fee): final values and what the fee cost
  real_value    nominal amounts between two price-index values (ISTAT FOI / NIC, Eurostat HICP) or yearly inflation
                rates: the value in the money of the other date, and the real return
  returns       total and annualised (CAGR) return between two values
"""

from __future__ import annotations

from datetime import date

from engine.domains.professional.finance import NOTICE, PersonalFinanceError


def _round(value: float, digits: int = 2) -> float:
    return round(value + 0.0, digits)


def _date(value) -> date:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise PersonalFinanceError(f"dates are YYYY-MM-DD, not {value!r}") from None


def xirr(flows: list[dict]) -> dict:
    """flows: [{date: YYYY-MM-DD, amount}] (outflows negative: money invested; inflows positive)."""
    if not isinstance(flows, list) or len(flows) < 2:
        raise PersonalFinanceError("xirr needs at least two flows [{date, amount}]")
    dated = sorted((_date(f.get("date")), float(f.get("amount"))) for f in flows)
    if not (any(a < 0 for _, a in dated) and any(a > 0 for _, a in dated)):
        raise PersonalFinanceError("xirr needs at least one negative and one positive amount")
    start = dated[0][0]
    times = [((d - start).days / 365, a) for d, a in dated]

    def npv(rate: float) -> float:
        return sum(a * (1 + rate) ** -t for t, a in times)

    low, high = -0.9999, 1.0
    while npv(low) * npv(high) > 0 and high < 1e6:
        high *= 2
    if npv(low) * npv(high) > 0:
        raise PersonalFinanceError("no rate makes the flows balance (no sign change of the NPV)")
    for _ in range(300):
        middle = (low + high) / 2
        if npv(low) * npv(middle) <= 0:
            high = middle
        else:
            low = middle
    rate = (low + high) / 2
    invested = -sum(a for _, a in dated if a < 0)
    returned = sum(a for _, a in dated if a > 0)
    signs = sum(1 for (_, a), (_, b) in zip(dated, dated[1:]) if a * b < 0)
    result = {"xirr_percent": _round(rate * 100, 4), "invested": _round(invested), "returned": _round(returned),
              "gain": _round(returned - invested), "days": (dated[-1][0] - start).days,
              "checks": {"NPV at the rate is 0": abs(npv(rate)) < 1e-6 * max(1.0, invested)}, "notice": NOTICE}
    if signs > 1:
        result["notes"] = ["the flows change sign more than once: more than one rate may balance them"]
    return result


def growth(*, initial=0, contribution=0, contributions_per_year: int = 12, gross_return_percent, fee_percent=0,
           years, entry_fee_percent=0) -> dict:
    """Final value with and without the yearly fee (taken pro rata each period from the invested value)."""
    years = int(years)
    if not 0 < years <= 100:
        raise PersonalFinanceError("years must be between 1 and 100")
    m = int(contributions_per_year or 12)
    gross, fee = float(gross_return_percent) / 100, float(fee_percent or 0) / 100
    entry = float(entry_fee_percent or 0) / 100
    initial, contribution = float(initial or 0), float(contribution or 0)

    def run(yearly_fee: float, entry_cost: float) -> tuple[float, list[float]]:
        period = (1 + gross) ** (1 / m) * (1 - yearly_fee) ** (1 / m) - 1
        value, by_year = initial * (1 - entry_cost), []
        for k in range(1, years * m + 1):
            value = value * (1 + period) + contribution * (1 - entry_cost)
            if k % m == 0:
                by_year.append(value)
        return value, by_year

    without, plain_years = run(0.0, 0.0)
    with_fees, fee_years = run(fee, entry)
    paid_in = initial + contribution * m * years
    return {"paid_in": _round(paid_in), "final_without_fees": _round(without), "final_with_fees": _round(with_fees),
            "cost_of_fees": _round(without - with_fees),
            "cost_share_of_final_value_percent": _round((without - with_fees) / without * 100 if without else 0, 2),
            "by_year": [{"year": y, "without_fees": _round(a), "with_fees": _round(b)}
                        for y, (a, b) in enumerate(zip(plain_years, fee_years), 1)],
            "notes": ["returns are an assumption, not a forecast; taxes not included"], "notice": NOTICE}


def real_value(amount, *, index_from=None, index_to=None, inflation_percent: list | None = None,
               nominal_final=None) -> dict:
    """The amount in the money of the other date: amount x index_to / index_from (or the product of 1 + rates)."""
    amount = float(amount)
    if index_from not in (None, "") and index_to not in (None, ""):
        factor = float(index_to) / float(index_from)
        method = f"index {float(index_to)} / {float(index_from)}"
    elif inflation_percent:
        factor = 1.0
        for rate in inflation_percent:
            factor *= 1 + float(rate) / 100
        method = "product of (1 + yearly inflation)"
    else:
        raise PersonalFinanceError("give index_from and index_to, or inflation_percent (one rate per year)")
    if factor <= 0:
        raise PersonalFinanceError("the price index values must be positive")
    result = {"amount": _round(amount), "price_factor": _round(factor, 6), "same_purchasing_power": _round(amount * factor),
              "cumulative_inflation_percent": _round((factor - 1) * 100, 3), "method": method, "notice": NOTICE}
    if nominal_final not in (None, ""):
        final = float(nominal_final)
        result["nominal_final"] = _round(final)
        result["real_final_in_start_money"] = _round(final / factor)
        result["real_return_percent"] = _round((final / factor / amount - 1) * 100, 3) if amount else None
    return result


def returns(start_value, end_value, *, years=None, start_date=None, end_date=None) -> dict:
    start_value, end_value = float(start_value), float(end_value)
    if start_value <= 0:
        raise PersonalFinanceError("the start value must be positive")
    if start_date and end_date:
        years = (_date(end_date) - _date(start_date)).days / 365
    total = end_value / start_value - 1
    result = {"total_return_percent": _round(total * 100, 4), "notice": NOTICE}
    if years not in (None, "") and float(years) > 0:
        result["years"] = _round(float(years), 4)
        result["annualised_percent"] = _round(((1 + total) ** (1 / float(years)) - 1) * 100, 4)
    return result
