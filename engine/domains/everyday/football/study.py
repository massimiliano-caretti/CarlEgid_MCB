"""
The whole measurement, as learned.py keeps it: three separate groups of finished seasons (never mixed)

  fit     the variables' coefficients (beyond_market.fit)
  choose  which variables stay: each must lower the score on these seasons alone and inside the others
  network the residual Poisson network (neural.py) trained on fit, sized and stopped on choose: switched ON in the
          saved result only when its judged score beats the current method's
  judge   measured ONCE with everything fixed: the score against the prices, the calibration of the likeliest market
          of each match, the slips of the N likeliest picks of each week, the value strategy per book

    measure(matches, today) -> the learned dict (the latest finished seasons are the judged ones)
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from engine.domains.everyday.football import beyond_market as bm, scores, value
from engine.domains.everyday.football.archive import season_code
from engine.domains.everyday.football.matches import Match
from engine.domains.everyday.football.slip import PROBABILITY_MARKETS

BANDS = ((0.6, 0.7), (0.7, 0.75), (0.75, 0.8), (0.8, 0.85), (0.85, 0.9), (0.9, 1.0))
SLIP_SIZES = (1, 3, 5, 8)
VALUE_BOOKS = (("best", "best price"), ("bet365", "bet365"), ("average", "market average"))


def _finished(matches: list[Match], today: date) -> list[str]:
    current = season_code(today)
    return sorted({m.season for m in matches if m.season != current})


def won(m: Match, key: str) -> bool:
    goals, r = m.home_goals + m.away_goals, m.result
    both = m.home_goals > 0 and m.away_goals > 0
    return {"1": r == 0, "X": r == 1, "2": r == 2, "1X": r != 2, "X2": r != 0, "12": r != 1,
            "over_1.5": goals > 1.5, "under_1.5": goals < 1.5, "over_2.5": goals > 2.5, "under_2.5": goals < 2.5,
            "over_3.5": goals > 3.5, "under_3.5": goals < 3.5, "goal": both, "no_goal": not both}[key]


def measure(matches: list[Match], today: date | None = None) -> dict:
    seasons = _finished(matches, today or date.today())
    if len(seasons) < 8:
        raise ValueError(f"only {len(seasons)} finished seasons: 8 are needed (5 fit, 3 choose... at least)")
    judge, choose, fit = tuple(seasons[-2:]), tuple(seasons[-5:-2]), tuple(seasons[-10:-5])
    fit_rows, choose_rows, judge_rows = (bm.rows(matches, s, ("I1", "I2"), ridge=0.5) for s in (fit, choose, judge))
    fitted = bm.fit(fit_rows)
    base = bm.score(choose_rows, {})
    kept = {k: c for k, c in fitted.items() if c and base - bm.score(choose_rows, {k: c}) > 0
            and bm.score(choose_rows, {x: y for x, y in fitted.items() if x != k}) - bm.score(choose_rows, fitted) > 0}
    from engine.domains.everyday.football import neural

    network, chosen = neural.train(fit_rows, choose_rows)            # the network: ON only if it beats the method
    network_judge, method_judge = neural.score(judge_rows, network), bm.score(judge_rows, kept)
    neural_part = {"enabled": network_judge < method_judge, "judge_score": network_judge, "method_score": method_judge,
                   **chosen, "network": network.to_dict()}
    picks = []
    for row in judge_rows:
        sharp = value.sharp_row(row)
        if sharp is None:
            continue
        lam, mu = bm.apply(sharp, kept)
        out = scores.markets(lam, mu, row.rho)
        key = max(PROBABILITY_MARKETS, key=lambda k: out[k])
        picks.append((row.match, out[key], won(row.match, key)))
    calibration = []
    for low, high in BANDS:
        group = [p for p in picks if low <= p[1] < high]
        if group:
            calibration.append({"forecast": f"{low:.0%}-{high:.0%}", "mean": sum(p[1] for p in group) / len(group),
                                "happened": sum(p[2] for p in group) / len(group), "picks": len(group)})
    weeks = defaultdict(list)
    for p in picks:
        weeks[p[0].day - timedelta(days=p[0].day.weekday())].append(p)
    slips = []
    for size in SLIP_SIZES:
        results = []
        for group in weeks.values():
            top = sorted(group, key=lambda p: -p[1])[:size]
            if len(top) == size:
                chance = 1.0
                for p in top:
                    chance *= p[1]
                results.append((chance, all(p[2] for p in top)))
        if results:
            slips.append({"picks": size, "weeks": len(results), "forecast": sum(r[0] for r in results) / len(results),
                          "won": sum(r[1] for r in results) / len(results)})
    value_rows = []
    for book, label in VALUE_BOOKS:
        for threshold in (0.02, 0.05):
            r = value.backtest(judge_rows, book, threshold, kept)
            if r.get("bets"):
                value_rows.append({"book": label, "edge_over": threshold, "bets": r["bets"], "hit": r["hit_rate"],
                                   "roi": r["roi"], "low": r["roi_low"], "high": r["roi_high"]})
    label = lambda s: f"20{s[:2]}/{s[2:]}"                                    # noqa: E731
    return {"measured_on": (today or date.today()).isoformat(),
            "split": {"fit": f"{label(fit[0])}-{label(fit[-1])}", "choose": f"{label(choose[0])}-{label(choose[-1])}",
                      "judge": f"{label(judge[0])}-{label(judge[-1])} ({len(picks)} matches)"},
            "coefficients": kept, "fitted": fitted,
            "scores": {"choose_market": base, "judge_market": bm.score(judge_rows, {}),
                       "judge_kept": bm.score(judge_rows, kept)},
            "calibration": calibration, "slips": slips, "value": value_rows, "neural": neural_part}


__all__ = ["measure", "won"]
