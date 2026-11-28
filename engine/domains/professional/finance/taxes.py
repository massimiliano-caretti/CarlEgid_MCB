"""
Italian household taxes computed from the versioned tables (tables.py): every function takes the tax year, reads the
table of that year (a missing year raises PersonalFinanceError, never a guess) and returns a dict with the result,
each step of the computation, the table's source and check date, and the notes of what was NOT computed.

  irpef_estimate     gross tax by brackets, work / pension / self-employment detraction, 19% detractions (health
                     franchise, mortgage interest cap, reductions by income, the 2025+ cap of art. 16-ter), the
                     2025+ employee measures, regional / municipal surcharges at the rates given
  checklist          the 730 / Redditi PF items of the year; with amounts, the detraction or deduction of each
  imu                one property: taxable base (rendita x 1.05 x multiplier), reductions, rate, months, share
  isee_estimate      ISR + 20% ISP over the equivalence scale (simplified: what is left out is listed)
  forfettario        flat-rate regime: taxable income by coefficient, 15% / 5% substitute tax, thresholds
  capital_gains      26% / 12.5% share, losses carried forward (4 years), the three regimes
  stamp_duty         0.2% on financial products (pro rata by days), 34.20 euro on current accounts over 5,000 euro
"""

from __future__ import annotations

from engine.domains.professional.finance import NOTICE, PersonalFinanceError
from engine.domains.professional.finance.tables import Table, table


def _money(value: float) -> float:
    return round(float(value) + 0.0, 2)


def _number(value, name: str, default: float | None = 0.0, minimum: float | None = 0.0) -> float:
    if value in (None, ""):
        if default is None:
            raise PersonalFinanceError(f"give {name}")
        return float(default)
    try:
        number = float(str(value).replace(",", ".")) if isinstance(value, str) else float(value)
    except (TypeError, ValueError):
        raise PersonalFinanceError(f"{name} must be a number, not {value!r}") from None
    if minimum is not None and number < minimum:
        raise PersonalFinanceError(f"{name} must be at least {minimum}")
    return number


def _result(entry: Table, **data) -> dict:
    data = {**data, "tax_year": entry.year, "source": entry.source, "checked": entry.checked}
    notes = list(data.pop("notes", [])) + list(entry.notes)
    if notes:
        data["notes"] = notes
    data["notice"] = NOTICE
    return data


# --------------------------------------------------------------------------- #
# IRPEF
# --------------------------------------------------------------------------- #

def bracket_tax(taxable: float, brackets) -> tuple[float, list[dict]]:
    """Progressive tax by brackets [(upper or None, rate), ...]; the steps per bracket."""
    tax, lower, steps = 0.0, 0.0, []
    for upper, rate in brackets:
        top = taxable if upper is None else min(taxable, upper)
        if top > lower:
            part = (top - lower) * rate
            tax += part
            steps.append({"from": lower, "to": top, "rate": rate, "tax": _money(part)})
        if upper is None or taxable <= upper:
            break
        lower = upper
    return tax, steps


def work_detraction(income: float, rule: dict, days: int = 365, fixed_term: bool = False) -> float:
    """Art. 13 TUIR: the detraction of employees / pensioners / self-employed for total income `income`."""
    flat_to, band2, band3 = rule["flat_up_to"], rule["band2"], rule["band3"]
    if income <= flat_to:
        amount = rule["flat"]
    elif income <= band2["to"]:
        amount = band2["base"] + band2["extra"] * (band2["to"] - income) / band2["width"]
    elif income <= band3["to"]:
        amount = band3["base"] * (band3["to"] - income) / band3["width"]
    else:
        amount = 0.0
    bonus = rule.get("bonus")
    if bonus and bonus["from"] < income <= bonus["to"]:
        amount += bonus["amount"]
    amount *= max(0, min(int(days), 365)) / 365
    if income <= flat_to:
        minimum = rule.get("minimum_fixed_term" if fixed_term else "minimum_permanent", rule.get("minimum", 0))
        amount = max(amount, minimum or 0)
    return amount


def _expense_cap(cap: dict, income: float, children: int, disabled_child: bool) -> float | None:
    if income <= cap["over"]:
        return None
    base = cap["base_up_to_100000"] if income <= 100000 else cap["base_over_100000"]
    coefficient = cap["disabled_child"] if disabled_child else cap["coefficients"][min(max(children, 0), 3)]
    return base * coefficient


def irpef_estimate(year, total_income, kind: str = "employee", *, deductions=0, work_days: int = 365,
                   fixed_term: bool = False, employment_income=None, health_expenses=0, mortgage_interest=0,
                   expenses_19=0, other_detractions=0, children: int = 0, disabled_child: bool = False,
                   regional_rate=None, municipal_rate=None) -> dict:
    """The IRPEF of one taxpayer for that tax year (an estimate: the inputs are the user's)."""
    entry = table("irpef", year)
    data = entry.data
    income = _number(total_income, "total_income", default=None)
    taxable = max(0.0, income - _number(deductions, "deductions"))
    gross, steps = bracket_tax(taxable, data["brackets"])
    notes: list[str] = []
    detractions: dict[str, float] = {}
    if kind in ("employee", "pension", "self_employed"):
        detractions["work"] = work_detraction(income, data[kind], work_days, fixed_term)
    elif kind not in ("none", ""):
        raise PersonalFinanceError("kind must be employee, pension, self_employed or none")

    d19 = data["rate_19"]
    health = max(0.0, _number(health_expenses, "health_expenses") - d19["health_franchise"]) * d19["rate"]
    mortgage = min(_number(mortgage_interest, "mortgage_interest"), d19["mortgage_interest_cap"]) * d19["rate"]
    capped_expenses = _number(expenses_19, "expenses_19")
    cap = data.get("expense_cap")
    if cap:
        limit = _expense_cap(cap, income, int(children or 0), bool(disabled_child))
        if limit is not None and capped_expenses > limit:
            notes.append(f"art. 16-ter TUIR: the 19% expenses ({capped_expenses:.2f}) are capped at {limit:.2f}")
            capped_expenses = limit
    others = capped_expenses * d19["rate"]
    high = data["high_income_19"]
    if income > high["from"]:
        factor = max(0.0, (high["to"] - income) / (high["to"] - high["from"]))
        others *= factor
        notes.append(f"19% detractions other than health and mortgage interest scaled by {factor:.4f} "
                     f"(total income over {high['from']})")
    if data.get("reduction_over_50000") and income > 50000:
        reduced = min(others + mortgage, data["reduction_over_50000"])
        notes.append(f"19% detractions (health excluded) reduced by {reduced:.2f} (income over 50,000)")
        take = min(others, reduced)
        others, mortgage = others - take, mortgage - (reduced - take)
    detractions.update({"health_19": health, "mortgage_interest_19": mortgage, "other_19": others,
                        "other": _number(other_detractions, "other_detractions")})

    measures = data.get("employee_measures")
    exempt_sum = 0.0
    if measures and kind == "employee":
        work = _number(employment_income, "employment_income", default=income)
        exempt = measures["exempt_sum"]
        if income <= exempt["total_income_up_to"]:
            rate = next((r for upper, r in exempt["bands"] if work <= upper), 0.0)
            exempt_sum = work * rate
        extra = measures["extra_detraction"]
        if extra["from"] < income <= extra["flat_to"]:
            detractions["employee_extra"] = extra["amount"]
        elif extra["flat_to"] < income <= extra["to"]:
            detractions["employee_extra"] = extra["amount"] * (extra["to"] - income) / (extra["to"] - extra["flat_to"])

    total_detractions = sum(detractions.values())
    net = max(0.0, gross - total_detractions)
    if total_detractions > gross:
        notes.append(f"detractions exceed the gross tax by {total_detractions - gross:.2f}: the excess is lost "
                     "(incapienza)")
    result = {"total_income": _money(income), "taxable_income": _money(taxable), "gross_tax": _money(gross),
              "brackets": steps, "detractions": {k: _money(v) for k, v in detractions.items() if v},
              "net_irpef": _money(net), "average_rate": round(net / income, 4) if income else 0.0}
    if exempt_sum:
        result["employee_exempt_sum"] = _money(exempt_sum)
        notes.append("employee_exempt_sum is paid in the payslip and is not income (L. 207/2024 art. 1 c. 4)")
    surcharges = {}
    if regional_rate not in (None, ""):
        surcharges["regional"] = _money(taxable * _number(regional_rate, "regional_rate") / 100)
    if municipal_rate not in (None, ""):
        surcharges["municipal"] = _money(taxable * _number(municipal_rate, "municipal_rate") / 100)
    if surcharges:
        result["surcharges"] = surcharges
        notes.append("surcharges computed as a flat rate on the taxable income: regions and comuni may use bands "
                     "and exemption thresholds of their own")
    else:
        notes.append("regional / municipal surcharges not computed: give the rates of the region and the comune")
    notes.append("family detractions (spouse, dependants) are not computed: give them in other_detractions")
    return _result(entry, **result, notes=notes)


# --------------------------------------------------------------------------- #
# 730 / Redditi PF checklist
# --------------------------------------------------------------------------- #

def checklist(year, amounts: dict | None = None) -> dict:
    entry = table("checklist", year)
    amounts = amounts or {}
    unknown = sorted(set(amounts) - {i["key"] for i in entry.data["items"]})
    rows = []
    for item in entry.data["items"]:
        row = {k: item[k] for k in ("key", "label", "kind", "rate", "cap", "source", "documents")}
        if item["franchise"]:
            row["franchise"] = item["franchise"]
        if item["note"]:
            row["note"] = item["note"]
        if item["key"] in amounts and item["rate"] is not None:
            spent = _number(amounts[item["key"]], item["key"])
            base = max(0.0, spent - item["franchise"])
            if item["cap"] is not None:
                base = min(base, item["cap"] - (item["franchise"] if item["key"] == "veterinary" else 0))
            row["amount"] = _money(spent)
            row["deduction" if item["kind"] == "deduction" else "detraction"] = _money(base * item["rate"])
        rows.append(row)
    notes = []
    if unknown:
        notes.append(f"not in the {entry.year} checklist (not checked for this year): {', '.join(unknown)}")
    return _result(entry, items=rows, notes=notes)


# --------------------------------------------------------------------------- #
# IMU
# --------------------------------------------------------------------------- #

def _multiplier(category: str, data: dict) -> int:
    category = category.strip().upper().replace(" ", "")
    multipliers = data["multipliers"]
    if category in multipliers:
        return multipliers[category]
    group = category[:1]
    if group in ("A", "B", "D") and group in multipliers:
        return multipliers[group]
    raise PersonalFinanceError(f"unknown cadastral category {category!r} (e.g. A/2, C/6, D/1)")


def imu(year, category: str = "", rendita=None, *, rate=None, months: int = 12, share=100, main_home: bool = False,
        reductions=(), reddito_dominicale=None, area_value=None) -> dict:
    """IMU of one property for the year (rate in percent, e.g. 1.06; the comune's rate)."""
    entry = table("imu", year)
    data = entry.data
    notes: list[str] = []
    if area_value not in (None, ""):
        base = _number(area_value, "area_value")
        method = "building land: market value at 1 January"
    elif reddito_dominicale not in (None, ""):
        land = data["land"]
        base = _number(reddito_dominicale, "reddito_dominicale") * land["revaluation"] * land["multiplier"]
        method = f"agricultural land: reddito dominicale x {land['revaluation']} x {land['multiplier']}"
    else:
        multiplier = _multiplier(category, data)
        base = _number(rendita, "rendita", default=None) * data["revaluation"] * multiplier
        method = f"rendita x {data['revaluation']} x {multiplier} ({category.upper()})"
    category = category.strip().upper().replace(" ", "")
    luxury = category in data["luxury"]
    if main_home and not luxury and not area_value and not reddito_dominicale:
        return _result(entry, taxable_base=_money(base), imu=0.0, method=method,
                       notes=["main home (abitazione principale) not in A/1, A/8, A/9: exempt (c. 740)"])
    if rate in (None, ""):
        rate_value = data["main_home_luxury_rate"] if (main_home and luxury) else data["base_rate"]
        notes.append(f"the comune's rate was not given: statutory {'main-home' if main_home else 'base'} rate "
                     f"{rate_value * 100:.2f}% used. Ask for the comune's rate of {entry.year}.")
    else:
        rate_value = _number(rate, "rate") / 100
        if rate_value > data["max_rate"] + 0.0008 + 1e-12:
            notes.append(f"rate {rate_value * 100:.2f}% is above the legal maximum ({data['max_rate'] * 100:.2f}%, "
                         "1.14% where the former TASI surcharge applies): check it")
    tax_factor, applied = 1.0, []
    for name in reductions or ():
        if name not in data["reductions"]:
            raise PersonalFinanceError(f"unknown reduction {name!r}: use {', '.join(data['reductions'])}")
        target, factor, label = data["reductions"][name]
        if target == "base":
            base *= factor
        else:
            tax_factor *= factor
        applied.append(label)
    months = max(0, min(int(months), 12))
    share_value = _number(share, "share") / 100
    yearly = base * rate_value * tax_factor * share_value * months / 12
    if main_home and luxury:
        detraction = min(yearly, data["main_home_detraction"] * months / 12)
        yearly -= detraction
        notes.append(f"main-home detraction {detraction:.2f} (A/1, A/8, A/9)")
    return _result(entry, taxable_base=_money(base), rate_percent=round(rate_value * 100, 4), months=months,
                   share_percent=round(share_value * 100, 2), reductions=applied, imu=_money(yearly),
                   instalments={data["instalments"][0]: _money(yearly / 2), data["instalments"][1]: _money(yearly / 2)},
                   method=method, notes=notes)


# --------------------------------------------------------------------------- #
# ISEE estimate
# --------------------------------------------------------------------------- #

def equivalence_scale(data: dict, members: int, children: int = 0, disabled: int = 0,
                      minor_children_working_parents: bool = False, child_under_3: bool = False) -> float:
    if members < 1:
        raise PersonalFinanceError("members must be at least 1")
    scale = data["scale"].get(members) or data["scale"][5] + data["scale_extra_member"] * (members - 5)
    if children >= 3:
        scale += data["children_bonus"][min(children, 5)]
    scale += data["disabled_member"] * max(0, disabled)
    if minor_children_working_parents:
        scale += data["working_parents_child_under_3" if child_under_3 else "working_parents_minor_children"]
    return scale


def isee_estimate(year, *, members: int, children: int = 0, incomes=0, employment_income=0, pension_income=0,
                  rent_paid=0, main_home_value=0, main_home_mortgage=0, other_property_value=0,
                  other_property_mortgage=0, movable_assets=0, government_bonds=0, disabled_members: int = 0,
                  minor_children_working_parents: bool = False, child_under_3: bool = False,
                  figurative_yield_rate=None) -> dict:
    """A simplified ISEE: values for the whole household (IMU values for the properties)."""
    entry = table("isee", year)
    data = entry.data
    members, children = int(members), int(children or 0)
    extra_children = max(0, children - 2)
    income = _number(incomes, "incomes")
    rent = min(_number(rent_paid, "rent_paid"), data["rent_deduction"] + data["rent_extra_per_child_over_2"]
               * extra_children)
    employment = min(_number(employment_income, "employment_income") * data["employment_deduction"]["rate"],
                     data["employment_deduction"]["cap"])
    pension = min(_number(pension_income, "pension_income") * data["pension_deduction"]["rate"],
                  data["pension_deduction"]["cap"])
    movable = _number(movable_assets, "movable_assets")
    bonds = min(_number(government_bonds, "government_bonds"), data["government_bonds_excluded"])
    movable_counted = max(0.0, movable - bonds)
    figurative = movable_counted * _number(figurative_yield_rate, "figurative_yield_rate") / 100 \
        if figurative_yield_rate not in (None, "") else 0.0
    isr = max(0.0, income + figurative - rent - employment - pension)

    home = max(0.0, _number(main_home_value, "main_home_value") - _number(main_home_mortgage, "main_home_mortgage"))
    allowance = data["main_home_allowance"] + data["main_home_extra_per_child_over_2"] * extra_children
    home_counted = max(0.0, home - allowance) * data["main_home_excess_share"]
    others = max(0.0, _number(other_property_value, "other_property_value")
                 - _number(other_property_mortgage, "other_property_mortgage"))
    movable_allowance = min(data["movable_allowance"] + data["movable_extra_per_member"] * (members - 1),
                            data["movable_allowance_cap"]) + data["movable_extra_per_child_over_2"] * extra_children
    movable_net = max(0.0, movable_counted - movable_allowance)
    isp = home_counted + others + movable_net
    ise = isr + data["assets_weight"] * isp
    scale = equivalence_scale(data, members, children, int(disabled_members or 0), minor_children_working_parents,
                              child_under_3)
    notes = ["simplified estimate: exempt incomes, maintenance payments, deductions for disabled members, vehicles "
             "and the details of each property are not computed; only the DSU processed by INPS is valid"]
    if figurative_yield_rate in (None, ""):
        notes.append("figurative yield of the movable assets not added: give the rate (average yield of 10-year "
                     "Treasury bonds of the reference year)")
    if bonds:
        notes.append(f"government bonds excluded: {bonds:.2f}")
    return _result(entry, isr=_money(isr), isp=_money(isp), ise=_money(ise), scale=round(scale, 2),
                   isee=_money(ise / scale), steps={"rent_deduction": _money(rent),
                                                    "employment_deduction": _money(employment),
                                                    "pension_deduction": _money(pension),
                                                    "figurative_yield": _money(figurative),
                                                    "main_home_counted": _money(home_counted),
                                                    "other_property": _money(others),
                                                    "movable_allowance": _money(movable_allowance),
                                                    "movable_counted": _money(movable_net)},
                   notes=notes)


# --------------------------------------------------------------------------- #
# Regime forfettario
# --------------------------------------------------------------------------- #

def forfettario(year, revenue, *, activity: str = "", coefficient=None, contributions_paid=0, startup: bool = False,
                employee_income=None) -> dict:
    entry = table("forfettario", year)
    data = entry.data
    revenue_value = _number(revenue, "revenue", default=None)
    if coefficient not in (None, ""):
        coefficient_value = _number(coefficient, "coefficient")
        coefficient_value = coefficient_value / 100 if coefficient_value > 1 else coefficient_value
        label = "coefficient given"
    elif activity in data["coefficients"]:
        coefficient_value, label = data["coefficients"][activity]
    else:
        raise PersonalFinanceError("give activity (one of " + ", ".join(data["coefficients"]) + ") or coefficient")
    income = revenue_value * coefficient_value
    taxable = max(0.0, income - _number(contributions_paid, "contributions_paid"))
    rate = data["startup_rate"] if startup else data["tax_rate"]
    notes = []
    if revenue_value > data["immediate_exit"]:
        notes.append(f"revenue over {data['immediate_exit']:.0f}: the regime ends in this same year (ordinary "
                     "taxation from the invoice that crosses the limit)")
    elif revenue_value > data["revenue_limit"]:
        notes.append(f"revenue over {data['revenue_limit']:.0f}: the regime ends from the next year")
    limit = data["employee_income_limit"]
    if employee_income not in (None, ""):
        if limit is None:
            notes.append("the employee-income limit of this year is not in the table: not checked")
        elif _number(employee_income, "employee_income") > limit:
            notes.append(f"employee / pension income over {limit:.0f} in the previous year: the regime is not "
                         "available")
    if startup:
        notes.append(f"5% for the first {data['startup_years']} years of a new activity, with the conditions of "
                     "c. 65 (no similar previous activity...)")
    notes.append("social security contributions are not computed: give those paid in the year (they are deducted)")
    return _result(entry, revenue=_money(revenue_value), coefficient=coefficient_value, activity=label,
                   income=_money(income), taxable_income=_money(taxable), rate=rate, tax=_money(taxable * rate),
                   notes=notes)


# --------------------------------------------------------------------------- #
# Capital gains and stamp duty
# --------------------------------------------------------------------------- #

def capital_gains(year, gain, *, government_bonds_share=0, losses=None, income_kind: str = "redditi_diversi") -> dict:
    """
    Tax on a realised gain (negative = a loss to carry forward). government_bonds_share: the part of the gain from
    government bonds (0-1). losses: [{year, amount}] still available (positive amounts), used oldest first.
    """
    entry = table("capital_gains", year)
    data = entry.data
    gain_value = _number(gain, "gain", default=None, minimum=None)
    share = _number(government_bonds_share, "government_bonds_share")
    share = share / 100 if share > 1 else share
    year = entry.year
    notes: list[str] = []
    if gain_value <= 0:
        last = year + data["loss_carry_years"]
        loss = -gain_value * (1 - share) + -gain_value * share * data["government_bonds_taxable_share"]
        return _result(entry, gain=_money(gain_value), tax=0.0, loss_to_carry=_money(loss), usable_until=last,
                       regimes=data["regimes"], notes=[f"a loss can offset capital gains (redditi diversi) up to "
                                                       f"tax year {last}"] + list(data["notes"]))
    taxable = gain_value * (1 - share) + gain_value * share * data["government_bonds_taxable_share"]
    used = []
    if losses and income_kind == "redditi_diversi":
        for loss in sorted(losses, key=lambda item: int(item.get("year", 0))):
            loss_year = int(loss.get("year", 0))
            if loss_year + data["loss_carry_years"] < year:
                notes.append(f"the {loss_year} loss expired at the end of {loss_year + data['loss_carry_years']}")
                continue
            take = min(taxable, _number(loss.get("amount"), "loss amount"))
            if take > 0:
                used.append({"year": loss_year, "used": _money(take)})
                taxable -= take
    elif losses:
        notes.append("capital income (redditi di capitale: fund / ETF proceeds) cannot be offset by losses")
    tax = taxable * data["rate"]
    return _result(entry, gain=_money(gain_value), taxable=_money(taxable), losses_used=used, rate=data["rate"],
                   tax=_money(tax), net_gain=_money(gain_value - tax), regimes=data["regimes"],
                   notes=notes + list(data["notes"]))


def stamp_duty(year, *, value=None, days: int = 365, average_balance=None, abroad: bool = False,
               company: bool = False) -> dict:
    """Bollo / IVAFE: on financial products (value at the statement date) or a current account (average balance)."""
    entry = table("stamp_duty", year)
    data = entry.data
    days = max(0, min(int(days), 366))
    if average_balance not in (None, ""):
        balance = _number(average_balance, "average_balance", minimum=None)
        flat = data["ivafe_current_account"] if abroad else data["current_account_flat"]
        due = flat * days / 365 if (company or balance > data["current_account_threshold"]) else 0.0
        return _result(entry, kind="current account" + (" abroad (IVAFE)" if abroad else ""),
                       average_balance=_money(balance), duty=_money(due))
    amount = _number(value, "value", default=None)
    rate = data["ivafe_rate"] if abroad else data["financial_products_rate"]
    due = amount * rate * days / 365
    notes = []
    if company and not abroad and due > data["company_cap"]:
        due = data["company_cap"]
        notes.append("capped at 14,000 euro (not a natural person)")
    return _result(entry, kind="financial products" + (" abroad (IVAFE)" if abroad else ""), value=_money(amount),
                   rate=rate, days=days, duty=_money(due), notes=notes)
