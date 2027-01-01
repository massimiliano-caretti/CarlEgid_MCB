"""
The Totocalcio play and its report (rules since 2022: engine/domains/everyday/football/pools.py).

  CouponMatch          one event of the coupon with its 1X2 probabilities and where they come from
  from_prices(...)     1X2 prices -> probabilities without the margin (Shin)
  from_site(percent)   the coupon site's own 1X2 estimate (the weakest source: only for events nothing else prices)
  report(...)          the play (signs per played event, the optional events chosen and why), the chance of a win of
                       every formula with one column, the systems for other budgets, the measured backtest, the
                       contest's prize pool and jackpot when known, the disclaimer
"""

from __future__ import annotations

from dataclasses import dataclass

from engine.domains.everyday.football import market, pools
from engine.domains.everyday.football.slip import DISCLAIMER

FORMULA_LABELS = {"F3": "Formula Tre (2 + 1)", "F5": "Formula Cinque (3 + 2)", "F7": "Formula Sette (4 + 3)",
                  "F9": "Formula Nove (6 + 3)", "F11": "Formula Undici (7 + 4)", "13": "Il 13 (8 + 5)"}
BUDGETS = (1, 12, 48, 96, 324, 1296)
# Measured on 2026-11-08 (MEASURED_NOTE): one column per formula, coupons of 8 + 12 real Serie A / B matches of the
# same week (2024-26, never used to choose anything), the optional events chosen by the agent. Filled by the backtest.
MEASURED: dict[str, dict] = {
    "F3": {"forecast": 0.17608, "happened": 0.20222, "wins": 91, "coupons": 450},
    "F5": {"forecast": 0.05517, "happened": 0.07111, "wins": 32, "coupons": 450},
    "F7": {"forecast": 0.01603, "happened": 0.01556, "wins": 7, "coupons": 450},
    "F9": {"forecast": 0.00387, "happened": 0.00444, "wins": 2, "coupons": 450},
    "F11": {"forecast": 0.00102, "happened": 0.0, "wins": 0, "coupons": 450},
    "13": {"forecast": 0.00027, "happened": 0.0, "wins": 0, "coupons": 450},
}
# the systems (the 5 likeliest optional events, then the best doubles / triples): formula -> columns -> measure
MEASURED_SYSTEMS = {"F11": {48: (0.0185, 0.0222, 10), 324: (0.0676, 0.0689, 31)},
                    "13": {48: (0.00525, 0.0111, 5), 324: (0.0204, 0.0156, 7)}}
MEASURED_NOTE = "450 coupons of 8 compulsory + 12 optional real Serie A / B matches of one week, 2024/25-2025/26"
# The REAL contests (calcioetotocalcio.it archive, 2022-2026): 123 of 195 with prices for the 8 compulsory and >= 5
# optional events; the agent's single column; won = its column right; payout = the formula's prize that week;
# returned = prizes won / EUR played. The prizes when the favourites win are low: many columns share them
MEASURED_REAL = {
    "F3": {"forecast": 0.1222, "happened": 0.1707, "wins": 21, "returned": 1.04, "mean_prize": 15, "our_prizes": "3-12"},
    "F5": {"forecast": 0.0340, "happened": 0.0407, "wins": 5, "returned": 0.81, "mean_prize": 132, "our_prizes": "10-30"},
    "F7": {"forecast": 0.0087, "happened": 0.0163, "wins": 2, "returned": 1.51, "mean_prize": 1029, "our_prizes": "50-136"},
    "F9": {"forecast": 0.0017, "happened": 0.0, "wins": 0, "returned": 0.0, "mean_prize": 4203, "our_prizes": "-"},
    "F11": {"forecast": 0.00044, "happened": 0.0, "wins": 0, "returned": 0.0, "mean_prize": 20514, "our_prizes": "-"},
    "13": {"forecast": 0.00011, "happened": 0.0, "wins": 0, "returned": 0.0, "mean_prize": 125778, "our_prizes": "-"},
}
REAL_CONTESTS = 123


@dataclass
class CouponMatch:
    home: str
    away: str
    league: str
    probabilities: list[float]                    # 1, X, 2
    source: str
    number: int = 0                               # its number on the coupon (1-20)


def from_prices(prices: dict) -> list[float] | None:
    if not all(prices.get(k) for k in ("1", "X", "2")):
        return None
    return market.implied([float(prices["1"]), float(prices["X"]), float(prices["2"])])


def from_site(percent: list[float] | None) -> list[float] | None:
    if not percent or len(percent) != 3 or sum(percent) <= 0:
        return None
    total = sum(percent)
    return [p / total for p in percent]


def _pct(p: float) -> str:
    if p <= 0:
        return "0%"
    return f"{100 * p:.3f}%" if p < 0.01 else f"{100 * p:.2f}%" if p < 0.1 else f"{100 * p:.1f}%"


def _one_in(p: float) -> str:
    return "-" if p <= 0 else f"1 in {round(1 / p):,}".replace(",", ".")


def report(fixed: list[CouponMatch], optional: list[CouponMatch], play: pools.Play, contest: dict | None = None) -> str:
    played = [fixed[i] for i in play.fixed] + [optional[i] for i in play.optional]
    chosen = {optional[i].number for i in play.optional}
    system = play.system
    lines = [f"# Totocalcio - {FORMULA_LABELS[play.formula]}" + (f", contest {contest['number']} ({contest['days']})"
                                                                  if contest else ""), ""]
    if contest and contest.get("closing"):
        lines += [f"Closes: {contest['closing']} (state: {contest.get('state') or '?'}).", ""]
    lines += ["## The column", "", "| # | Event | 1 | X | 2 | Play | Chance right | Source |", "|---|---|---|---|---|---|---|---|"]
    for m, signs, covered in zip(played, system.signs, system.covered):
        p = m.probabilities
        lines.append(f"| {m.number} | {m.home} - {m.away} ({m.league}) | {100 * p[0]:.0f}% | {100 * p[1]:.0f}% | "
                     f"{100 * p[2]:.0f}% | **{signs}** | {100 * covered:.0f}% | {m.source} |")
    lines += ["", f"**Chance that this play wins ({len(played)} of {len(played)} right): {_pct(system.probability_all)}** "
              f"({_one_in(system.probability_all)}); {system.columns} column(s), {system.columns * pools.COLUMN_EUR:.0f} "
              "EUR. Only all right pays (one prize category)."]
    others = [m for m in optional if m.number not in chosen]
    if others:
        lines += ["", "Optional events chosen: the most predictable ones (with one column this choice is exactly the "
                  "best). Left out: " + ", ".join(f"{m.number} {m.home}-{m.away} (best sign {100 * max(m.probabilities):.0f}%)"
                                                   for m in sorted(others, key=lambda m: -max(m.probabilities)))]
    lines += ["", "## Every formula with one column (the same coupon)", "",
              "| Formula | Events | Chance of a win | About |", "|---|---|---|---|"]
    fixed_p, optional_p = [m.probabilities for m in fixed], [m.probabilities for m in optional]
    for formula in pools.FORMULAS:
        try:
            one = pools.choose(fixed_p, optional_p, formula, 1)
        except ValueError:
            continue
        n_fixed, k = pools.FORMULAS[formula]
        lines.append(f"| {FORMULA_LABELS[formula]} | {n_fixed + k} | {_pct(one.system.probability_all)} | "
                     f"{_one_in(one.system.probability_all)} |")
    if play.formula in pools.MAX_COLUMNS:
        lines += ["", f"## {FORMULA_LABELS[play.formula]} with a system (doubles / triples)", "",
                  "| Columns (EUR) | Doubles | Triples | Chance of a win |", "|---|---|---|---|"]
        for budget in BUDGETS:
            if budget > pools.MAX_COLUMNS[play.formula]:
                continue
            other = pools.choose(fixed_p, optional_p, play.formula, budget, exhaustive_limit=0)
            lines.append(f"| {other.system.columns} | {other.system.doubles} | {other.system.triples} | "
                         f"{_pct(other.system.probability_all)} |")
    if play.formula in MEASURED_SYSTEMS:
        lines.append("Measured systems: " + "; ".join(
            f"{cols} columns forecast {_pct(f)}, happened {_pct(h)} ({w} of 450)"
            for cols, (f, h, w) in MEASURED_SYSTEMS[play.formula].items()) + ".")
    if contest and contest.get("pool"):
        lines += ["", f"Prize pool of {FORMULA_LABELS['13']} last known: {contest['pool']}."]
    lines += ["", f"## Measured on {REAL_CONTESTS} real contests (2022-2026), one column per formula", "",
              "| Formula | Forecast | Won | Mean prize (EUR) | Prize when this column won | Returned per EUR |",
              "|---|---|---|---|---|---|"]
    for formula, m in MEASURED_REAL.items():
        lines.append(f"| {FORMULA_LABELS[formula].split(' (')[0]} | {_pct(m['forecast'])} | {_pct(m['happened'])} "
                     f"({m['wins']}) | {m['mean_prize']:,} | {m['our_prizes']} | {100 * m['returned']:.0f}% |")
    lines.append("When the favourites win, many columns share the prize: a likely column wins often and pays little.")
    if MEASURED:
        lines += ["", f"Also measured ({MEASURED_NOTE}), one column: " + "; ".join(
            f"{FORMULA_LABELS[f].split(' (')[0]} forecast {_pct(m['forecast'])}, happened {_pct(m['happened'])} "
            f"({m['wins']} of {m['coupons']})" for f, m in MEASURED.items()) + "."]
    lines += ["", "The pools are long shots by design: the chance above is the highest this coupon allows for the "
              "columns played; nothing makes a win sure.", "", f"> {DISCLAIMER}"]
    return "\n".join(lines)


__all__ = ["BUDGETS", "FORMULA_LABELS", "MEASURED", "CouponMatch", "from_prices", "from_site", "report"]
