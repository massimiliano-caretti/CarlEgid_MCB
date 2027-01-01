"""
Employment calculations of Italian law: TFR (severance pay) and notice periods, computed from the figures given.

TFR (art. 2120 c.c.)
  yearly quota      the pay of the year divided by 13.5
  contribution      0.50% of the pay is deducted from the quota (art. 3 L. 297/1982, the guarantee fund)
  revaluation       on 31 December the fund of the previous 31 December grows by 1.5% fixed plus 75% of the increase of
                    the ISTAT FOI index (December on December); for the year the employment ends, pro rata by months
  substitute tax    17% on the revaluation (art. 11 c. 3 D.Lgs. 47/2000, rate of art. 1 c. 623 L. 190/2014), paid by
                    the employer and taken from the fund
  The ISTAT increase is NOT known offline: the caller gives it for every year with a fund to revalue (ISTAT
  publishes the TFR revaluation coefficient every month). The tax on the TFR at the end of employment (separate
  taxation with the average rate of the last five years) is not computed.

Notice (art. 2118 c.c.): the length comes from the collective agreement (CCNL) of the employee, by level and seniority;
the caller gives the agreement's table or the length. The end date runs on calendar days / months from the day after
the notice is received, and the indemnity in lieu of notice is the pay of that period (monthly pay / the agreement's
divisor per day). Pure functions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta

from engine.domains.professional.legal.deadlines import add_months, parse_date

QUOTA_DIVISOR = 13.5
CONTRIBUTION_RATE = 0.005
FIXED_REVALUATION = 1.5           # percent
ISTAT_SHARE = 0.75
SUBSTITUTE_TAX = 0.17
DEFAULT_DIVISOR = 26              # days of pay per month in many agreements (some use 30, or 22 for hours)


def _money(value: float) -> float:
    return round(value + 0.0, 2)


@dataclass
class TfrYear:
    year: int
    pay: float
    months: int
    quota: float
    contribution: float
    revaluation_rate: float          # percent
    revaluation: float
    tax: float
    fund_end: float

    def as_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class TfrResult:
    years: list[TfrYear] = field(default_factory=list)
    rules: list[str] = field(default_factory=list)

    @property
    def total(self) -> float:
        return self.years[-1].fund_end if self.years else 0.0

    def as_dict(self) -> dict:
        return {"years": [y.as_dict() for y in self.years], "gross_tfr": self.total, "rules_applied": self.rules,
                "not_computed": ["the income tax on the TFR paid at the end of employment (separate taxation)",
                                 "advances already paid, pension-fund transfers and agreement-specific pay items "
                                 "unless reflected in the pay given"]}


def compute_tfr(years: list[dict], opening_fund: float = 0.0) -> TfrResult:
    """
    years: [{year, pay (gross pay of the year that counts for TFR), months (default 12), istat_increase (percent,
    the FOI increase used for the revaluation of the fund of that year)}], in order. ValueError on bad input.
    """
    if not years:
        raise ValueError("give at least one year with its pay")
    result = TfrResult(rules=[
        "yearly quota = pay / 13.5 (art. 2120 c. 1 c.c.)",
        "minus 0.50% of the pay, the guarantee-fund contribution (art. 3 L. 297/1982)",
        "revaluation of the fund at the previous 31 December: 1.5% + 75% of the ISTAT FOI increase "
        "(art. 2120 c. 4 c.c.), pro rata by months in a partial year",
        "17% substitute tax on the revaluation (art. 11 c. 3 D.Lgs. 47/2000; art. 1 c. 623 L. 190/2014)"])
    fund = float(opening_fund or 0.0)
    previous = None
    for row in sorted(years, key=lambda r: int(r.get("year") or 0)):
        year = int(row.get("year") or 0)
        if not 1982 <= year <= 2100:
            raise ValueError(f"year out of range: {row.get('year')!r}")
        if previous is not None and year != previous + 1:
            raise ValueError(f"years must be consecutive ({previous} then {year})")
        previous = year
        pay = float(row.get("pay") or 0.0)
        months = int(row.get("months") or 12)
        if pay < 0 or not 1 <= months <= 12:
            raise ValueError(f"{year}: pay must be >= 0 and months between 1 and 12")
        rate = 0.0
        revaluation = 0.0
        if fund > 0:
            if row.get("istat_increase") in (None, ""):
                raise ValueError(f"{year}: the ISTAT FOI increase is needed to revalue the fund (istat_increase, "
                                 "percent; ISTAT publishes it)")
            # art. 2120 c.4 c.c.: only the fixed 1.5 % is pro-rated by months; the 75 % share uses the ISTAT increase
            # measured up to the leaving month
            rate = FIXED_REVALUATION * months / 12 + ISTAT_SHARE * float(row["istat_increase"])
            revaluation = fund * rate / 100
        tax = revaluation * SUBSTITUTE_TAX
        quota = pay / QUOTA_DIVISOR
        contribution = pay * CONTRIBUTION_RATE
        fund = fund + revaluation - tax + quota - contribution
        result.years.append(TfrYear(year, _money(pay), months, _money(quota), _money(contribution), round(rate, 4),
                                    _money(revaluation), _money(tax), _money(fund)))
    return result


def pick_notice(table: list[dict], level: str, seniority_years: float) -> dict:
    """
    The row of the agreement's notice table for a level and a seniority: rows {level, min_years, max_years
    (exclusive, empty = no limit), days | months}. ValueError when no row matches.
    """
    wanted = str(level or "").strip().lower()
    for row in table or []:
        if str(row.get("level", "")).strip().lower() != wanted:
            continue
        low = float(row.get("min_years") or 0)
        high = row.get("max_years")
        if seniority_years >= low and (high in (None, "") or seniority_years < float(high)):
            return row
    raise ValueError(f"no row of the notice table for level {level!r} and {seniority_years} years of seniority")


def compute_notice(received, *, days: int = 0, months: int = 0, monthly_pay: float = 0.0,
                   divisor: int = DEFAULT_DIVISOR) -> dict:
    """End of the notice period and the indemnity in lieu of notice (calendar count from the day after receipt)."""
    start = parse_date(received)
    days, months = int(days or 0), int(months or 0)
    if (days <= 0) == (months <= 0):
        raise ValueError("give the notice either in days or in months")
    if divisor <= 0:
        raise ValueError("divisor must be positive")
    end = start + timedelta(days=days) if days else add_months(start, months)
    daily = float(monthly_pay or 0) / divisor
    indemnity = float(monthly_pay or 0) * months if months else daily * days
    return {"received": start.isoformat(), "notice": f"{days} days" if days else f"{months} months",
            "last_day": end.isoformat(), "daily_pay": _money(daily) if monthly_pay else None,
            "indemnity_in_lieu": _money(indemnity) if monthly_pay else None,
            "rules_applied": ["notice by the collective agreement (art. 2118 c.c.)",
                              "calendar count from the day after the notice is received; months by the common "
                              "calendar",
                              f"indemnity in lieu: monthly pay x months, or monthly pay / {divisor} x days"],
            "not_covered": ["agreements that start the notice on the 1st or the 16th of the month, or count "
                            "working days: apply the agreement's rule",
                            "holidays, sickness and leave during the notice suspend it under many agreements"]}
