"""
Loans and mortgages: amortisation schedules, early repayment, surroga (moving the mortgage to another bank) and TAEG.

  schedule          French (constant instalment) or Italian (constant principal) amortisation; checked by the final
                    balance 0 and the principal parts adding up to the loan; the French instalment cross-checked with
                    numpy-financial when it is installed
  early_repayment   a partial repayment after n instalments: shorter term or lower instalment, interest saved
  surroga           the residual debt at a new rate (and costs): new instalment, interest saved, months to break even
  taeg              the annual percentage rate (TAEG / APR, Directive 2008/48/EC annex I and 2014/17/EU annex I):
                    the X with sum(drawdowns (1+X)^-t) = sum(payments and charges (1+X)^-t), t in years; solved by
                    bisection and checked by the equation itself

Rates are ANNUAL NOMINAL percentages (TAN, e.g. 3.5), instalments per period `frequency` (12 = monthly).
"""

from __future__ import annotations

from engine.domains.professional.finance import NOTICE, PersonalFinanceError

MAX_PERIODS = 1200                  # 100 years of monthly instalments
SHOWN_ROWS = 360


def _round(value: float) -> float:
    return round(value + 0.0, 2)


def _periods(years=None, months=None, periods=None, frequency: int = 12) -> int:
    if periods not in (None, ""):
        n = int(periods)
    elif months not in (None, ""):
        n = round(float(months) * frequency / 12)
    elif years not in (None, ""):
        n = round(float(years) * frequency)
    else:
        raise PersonalFinanceError("give the duration: years, months or periods")
    if not 1 <= n <= MAX_PERIODS:
        raise PersonalFinanceError(f"the number of instalments must be between 1 and {MAX_PERIODS}")
    return n


def _rate(annual_percent, frequency: int) -> float:
    value = float(annual_percent)
    if value < 0 or value > 100:
        raise PersonalFinanceError("the annual rate is a percentage between 0 and 100 (e.g. 3.5)")
    return value / 100 / frequency


def french_payment(principal: float, i: float, n: int) -> float:
    return principal / n if i == 0 else principal * i / (1 - (1 + i) ** -n)


def amortise(principal: float, i: float, n: int, method: str = "french") -> list[dict]:
    if method not in ("french", "italian"):
        raise PersonalFinanceError("method must be french (constant instalment) or italian (constant principal)")
    if principal <= 0:
        raise PersonalFinanceError("the loan amount must be positive")
    rows, balance = [], principal
    payment = french_payment(principal, i, n)
    for k in range(1, n + 1):
        interest = balance * i
        principal_part = payment - interest if method == "french" else principal / n
        if k == n:
            principal_part = balance                         # the last instalment closes the rounding residue
        balance -= principal_part
        rows.append({"period": k, "instalment": principal_part + interest, "interest": interest,
                     "principal": principal_part, "balance": max(0.0, balance)})
    return rows


def _independent_payment(principal: float, i: float, n: int) -> float | None:
    try:
        import numpy_financial
    except ImportError:
        return None
    return float(-numpy_financial.pmt(i, n, principal))


def schedule(principal, annual_rate, *, years=None, months=None, periods=None, method: str = "french",
             frequency: int = 12) -> dict:
    frequency = int(frequency or 12)
    principal, n = float(principal), _periods(years, months, periods, frequency)
    i = _rate(annual_rate, frequency)
    rows = amortise(principal, i, n, method)
    total_interest = sum(r["interest"] for r in rows)
    checks = {"final balance 0": abs(rows[-1]["balance"]) < 0.005,
              "principal parts add up to the loan": abs(sum(r["principal"] for r in rows) - principal) < 0.005}
    if method == "french":
        independent = _independent_payment(principal, i, n)
        if independent is not None:
            checks["instalment equals numpy-financial pmt"] = abs(independent - rows[0]["instalment"]) < 1e-6
    shown = [{k: (_round(v) if isinstance(v, float) else v) for k, v in r.items()} for r in rows[:SHOWN_ROWS]]
    result = {"method": method, "loan": _round(principal), "annual_rate_percent": float(annual_rate),
              "instalments": n, "frequency": frequency, "first_instalment": _round(rows[0]["instalment"]),
              "last_instalment": _round(rows[-1]["instalment"]), "total_interest": _round(total_interest),
              "total_paid": _round(principal + total_interest), "checks": checks, "schedule": shown,
              "notice": NOTICE}
    if n > SHOWN_ROWS:
        result["schedule_note"] = f"first {SHOWN_ROWS} of {n} rows shown; export the schedule for all of them"
    result["rows_all"] = rows
    return result


def early_repayment(principal, annual_rate, *, years=None, months=None, periods=None, paid_instalments: int,
                    amount, mode: str = "reduce_term", penalty_percent=0, frequency: int = 12) -> dict:
    """A partial repayment right after instalment `paid_instalments` of a French loan."""
    frequency = int(frequency or 12)
    principal, n = float(principal), _periods(years, months, periods, frequency)
    i = _rate(annual_rate, frequency)
    paid = int(paid_instalments)
    if not 0 <= paid < n:
        raise PersonalFinanceError(f"paid_instalments must be between 0 and {n - 1}")
    rows = amortise(principal, i, n)
    residual = rows[paid - 1]["balance"] if paid else principal
    extra = float(amount)
    if not 0 < extra <= residual + 0.005:
        raise PersonalFinanceError(f"the repayment must be positive and at most the residual debt {residual:.2f}")
    left = n - paid
    interest_before = sum(r["interest"] for r in rows[paid:])
    new_residual = residual - extra
    payment = rows[0]["instalment"]
    if new_residual <= 0.005:
        new_rows, new_payment, new_left = [], 0.0, 0
    elif mode == "reduce_payment":
        new_left = left
        new_rows = amortise(new_residual, i, new_left)
        new_payment = new_rows[0]["instalment"]
    elif mode == "reduce_term":
        new_rows, balance = [], new_residual
        while balance > 0.005 and len(new_rows) < MAX_PERIODS:
            interest = balance * i
            principal_part = min(payment - interest, balance)
            balance -= principal_part
            new_rows.append({"interest": interest, "principal": principal_part})
        new_left, new_payment = len(new_rows), payment
    else:
        raise PersonalFinanceError("mode must be reduce_term or reduce_payment")
    interest_after = sum(r["interest"] for r in new_rows)
    penalty = extra * float(penalty_percent or 0) / 100
    return {"residual_debt_before": _round(residual), "repayment": _round(extra), "residual_debt_after":
            _round(max(0.0, new_residual)), "mode": mode, "instalment_before": _round(payment),
            "instalment_after": _round(new_payment), "instalments_left_before": left,
            "instalments_left_after": new_left, "interest_left_before": _round(interest_before),
            "interest_left_after": _round(interest_after), "interest_saved": _round(interest_before - interest_after),
            "penalty": _round(penalty), "net_saving": _round(interest_before - interest_after - penalty),
            "notes": ["Housing mortgages of natural persons: no early-repayment penalty (art. 120-ter TUB)."],
            "notice": NOTICE}


def surroga(residual, remaining_months, current_rate, new_rate, *, costs=0, frequency: int = 12) -> dict:
    """Moving the residual debt to a new rate for the same remaining term."""
    frequency = int(frequency or 12)
    residual, n = float(residual), _periods(months=remaining_months, frequency=frequency)
    old_i, new_i = _rate(current_rate, frequency), _rate(new_rate, frequency)
    old_rows, new_rows = amortise(residual, old_i, n), amortise(residual, new_i, n)
    old_payment, new_payment = old_rows[0]["instalment"], new_rows[0]["instalment"]
    old_interest, new_interest = sum(r["interest"] for r in old_rows), sum(r["interest"] for r in new_rows)
    saving = old_payment - new_payment
    costs = float(costs or 0)
    break_even = None
    if saving > 0:
        cumulative, break_even = 0.0, None
        for k in range(1, n + 1):
            cumulative += saving
            if cumulative >= costs:
                break_even = k
                break
    return {"residual_debt": _round(residual), "instalments_left": n, "instalment_now": _round(old_payment),
            "instalment_new": _round(new_payment), "saving_per_instalment": _round(saving),
            "interest_now": _round(old_interest), "interest_new": _round(new_interest),
            "interest_saved": _round(old_interest - new_interest), "costs": _round(costs),
            "net_saving": _round(old_interest - new_interest - costs), "break_even_instalment": break_even,
            "notes": ["Surroga (art. 120-quater TUB): the old and the new bank may not charge the borrower for "
                      "the transfer; notary and valuation costs are borne by the new bank."], "notice": NOTICE}


def taeg_from_flows(drawdowns: list[tuple[float, float]], payments: list[tuple[float, float]]) -> float:
    """The annual X with sum(a (1+X)^-t) over drawdowns = the same over payments; t in years."""
    def gap(x: float) -> float:
        return sum(a * (1 + x) ** -t for t, a in drawdowns) - sum(a * (1 + x) ** -t for t, a in payments)

    low, high = -0.99, 10.0
    if gap(low) * gap(high) > 0:
        raise PersonalFinanceError("no TAEG between -99% and 1000%: check the flows")
    for _ in range(200):
        middle = (low + high) / 2
        if gap(low) * gap(middle) <= 0:
            high = middle
        else:
            low = middle
    return (low + high) / 2


def taeg(principal, annual_rate, *, years=None, months=None, periods=None, upfront_costs=0, periodic_costs=0,
         frequency: int = 12, method: str = "french") -> dict:
    """TAEG of a loan with costs paid at the start (deducted from what is received) and with every instalment."""
    frequency = int(frequency or 12)
    principal, n = float(principal), _periods(years, months, periods, frequency)
    i = _rate(annual_rate, frequency)
    rows = amortise(principal, i, n, method)
    upfront, periodic = float(upfront_costs or 0), float(periodic_costs or 0)
    if upfront >= principal:
        raise PersonalFinanceError("the upfront costs must be lower than the loan")
    drawdowns = [(0.0, principal - upfront)]
    payments = [(k / frequency, r["instalment"] + periodic) for k, r in enumerate(rows, 1)]
    x = taeg_from_flows(drawdowns, payments)
    residual = sum(a * (1 + x) ** -t for t, a in drawdowns) - sum(a * (1 + x) ** -t for t, a in payments)
    return {"taeg_percent": round(x * 100, 3), "tan_percent": float(annual_rate),
            "effective_rate_without_costs_percent": round(((1 + i) ** frequency - 1) * 100, 3),
            "amount_received": _round(principal - upfront), "total_paid": _round(sum(a for _, a in payments)),
            "checks": {"discounted flows balance at the TAEG": abs(residual) < 0.01},
            "notes": ["Costs that are optional or not known to the lender (e.g. some insurance) are excluded from "
                      "the legal TAEG; include here only those the contract imposes."], "notice": NOTICE}
