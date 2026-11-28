"""
One match and a whole slip, from the archive, the prices and the news.

  resolve(name, known)    a team as the user writes it ("Juve", "l'Inter", "Hellas") -> the archive's name
  analyse(...)            one match: the base (the sharpest prices without margin, else the goal model), the measured
                          variables (learned.py), the news factors (context.py), every market's probability and fair
                          price, the value of each price offered, and the five pillars of the reasoning
  compose(analyses, ...)  the slip: mode "probability" (the most likely market of each match, the slip's chance) or
                          "value" (only the prices worth more than they pay, by edge)
  report(...)             the Markdown report with the mandatory disclaimer

Probabilities, never stakes.
"""

from __future__ import annotations

import difflib
import math
import re
from dataclasses import dataclass, field
from datetime import date

from engine.domains.everyday.football import LEAGUES, FootballError, beyond_market, context, market, neural, scores, value
from engine.domains.everyday.football.archive import season_code
from engine.domains.everyday.football.features import Archive, derby
from engine.domains.everyday.football.matches import Match
from engine.domains.everyday.football.model import Ratings

ALIASES = {"juve": "Juventus", "inter milan": "Inter", "internazionale": "Inter", "ac milan": "Milan",
           "hellas": "Verona", "hellas verona": "Verona", "as roma": "Roma", "ss lazio": "Lazio", "samp": "Sampdoria",
           "viola": "Fiorentina", "atalanta bc": "Atalanta", "ssc napoli": "Napoli", "toro": "Torino",
           "sudtirol": "Sudtirol", "südtirol": "Sudtirol", "entella": "Virtus Entella", "stabia": "Juve Stabia"}
PROBABILITY_MARKETS = ("1", "X", "2", "1X", "X2", "12", "over_1.5", "under_1.5", "over_2.5", "under_2.5",
                       "over_3.5", "under_3.5", "goal", "no_goal")
LABELS = {"1": "1", "X": "X", "2": "2", "1X": "1X", "X2": "X2", "12": "12", "over_1.5": "Over 1.5",
          "under_1.5": "Under 1.5", "over_2.5": "Over 2.5", "under_2.5": "Under 2.5", "over_3.5": "Over 3.5",
          "under_3.5": "Under 3.5", "goal": "Goal", "no_goal": "NoGoal"}
RHO = -0.05
DISCLAIMER = (
    "DISCLAIMER - statistical information, not betting advice. These are estimates from past data and the prices "
    "of the market: football is random, and red cards, penalties, injuries in the match and refereeing errors cannot "
    "be foreseen. A slip multiplies the chances (and the bookmaker's margin) of every match. The value figures are "
    "measured on past seasons with wide uncertainty and do not promise a profit; bookmakers limit accounts that win. "
    "Bet only what you can afford to lose, only if of age (18+) and where it is legal. Help in Italy: Telefono Verde "
    "nazionale per le problematiche legate al gioco d'azzardo 800 558 822 (Istituto Superiore di Sanita).")


def _clean(name: str) -> str:
    text = re.sub(r"^(?:l'|il |la |lo |i |gli |le )", "", str(name or "").strip().lower())
    return re.sub(r"\s+", " ", text)


def resolve(name: str, known: list[str]) -> str:
    text = _clean(name)
    if not text:
        raise FootballError("a team name is missing")
    by_lower = {k.lower(): k for k in known}
    if text in by_lower:
        return by_lower[text]
    if text in ALIASES and ALIASES[text] in known:
        return ALIASES[text]
    starts = [k for k in known if k.lower().startswith(text) or text.startswith(k.lower())]
    if len(starts) == 1:
        return starts[0]
    close = difflib.get_close_matches(text, list(by_lower), n=1, cutoff=0.75)
    if close:
        return by_lower[close[0]]
    raise FootballError(f"team not in the archive: {name!r} (known: {', '.join(sorted(known)[:40])}...)")


@dataclass
class Analysis:
    league: str
    day: date
    home: str
    away: str
    base: str                                     # "prices (<book>)" or "goal model"
    lam: float
    mu: float
    probabilities: dict[str, float]
    top_scores: list
    offers: list[dict]                            # value.edges of every book that priced the match
    pillars: dict[str, list[str]]
    factors: context.Factors
    model_goals: tuple[float, float] | None = None
    market_goals: tuple[float, float] | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def title(self) -> str:
        return f"{self.home} - {self.away}"


def _style(archive: Archive, team: str, day: date) -> str:
    recent = archive.previous(team, day)[-19:]
    if len(recent) < 5:
        return f"{team}: too few recent matches for a style"
    scored = sum(m.home_goals if m.home == team else m.away_goals for m in recent) / len(recent)
    conceded = sum(m.away_goals if m.home == team else m.home_goals for m in recent) / len(recent)
    total = scored + conceded
    kind = "open matches" if total >= 3.0 else "closed matches" if total <= 2.2 else "average matches"
    return f"{team}: {scored:.2f} scored, {conceded:.2f} conceded per match in the last {len(recent)} ({kind})"


_NETWORKS: dict = {}


def _network(learned: dict):
    """The saved network when the study switched it on (None: off, or trained on other variables)."""
    part = learned.get("neural") or {}
    if not part.get("enabled") or not part.get("network"):
        return None
    key = id(part["network"])
    if key not in _NETWORKS:
        _NETWORKS.clear()
        _NETWORKS[key] = neural.Network.from_dict(part["network"])
    return _NETWORKS[key]


def analyse(archive: Archive, ratings: Ratings, learned: dict, league: str, day: date, home: str, away: str,
            books: dict | None = None, news: dict | None = None) -> Analysis:
    if league not in LEAGUES:
        raise FootballError(f"league {league!r}: only {', '.join(f'{k} ({v})' for k, v in LEAGUES.items())}")
    books = {k: v for k, v in (books or {}).items() if v}
    model_lam, model_mu = ratings.expected_goals(home, away, league)
    warnings = [f"{t} has no match in the archive: rated as the weakest quarter of {LEAGUES[league]}"
                for t in (home, away) if not ratings.known(t)]
    base_name, lam, mu, market_goals = "goal model (no prices)", model_lam, model_mu, None
    for book in value.SHARP_BOOKS + ("bet365", "best"):
        fair = value.fair_from(books.get(book, {}), RHO)
        if fair:
            base_name, (lam, mu) = f"prices without margin ({book})", fair
            market_goals = fair
            break
    probe = Match(league, season_code(day), day, home, away, 0, 0)
    row = beyond_market.Row(probe, lam, mu, RHO, *beyond_market._values(archive, probe, model_lam, model_mu, lam, mu))
    coefficients = learned.get("coefficients") or {}
    network = _network(learned)
    if network is not None:                            # the network beat the method on the judged seasons
        home_x, away_x = neural.correction(network, row)
        lam, mu = row.lam * home_x, row.mu * away_x
    else:
        lam, mu = beyond_market.apply(row, coefficients)
    if network is not None:
        measured = ["the residual network (switched on by the study: it beat the method on the judged seasons)"]
    else:
        measured = [f"{k} {v:+.2f} (x{math.exp(v * row.home.get(k, 0)):.2f} home, x{math.exp(v * row.away.get(k, 0)):.2f} "
                    f"away)" for k, v in coefficients.items() if row.home.get(k) or row.away.get(k)]
    found = context.factors(news, market_goals is not None, ratings.home.get(league, 0.0))
    lam, mu = lam * found.home, mu * found.away
    out = scores.markets(lam, mu, RHO)
    probabilities = {k: out[k] for k in PROBABILITY_MARKETS}
    offers = []
    for book, prices in books.items():
        for item in value.edges(probabilities, prices):
            offers.append({**item, "book": book})
    h, a = archive.state(home, probe), archive.state(away, probe)

    def stakes(team, s) -> str:
        bits = [f"{s.position}th, {s.points} pts, {s.left} left"]
        bits += ["can still climb to a goal above"] if s.chasing else []
        bits += ["in the relegation fight"] if s.threatened else []
        bits += ["NOTHING to play for"] if s.dead else []
        bits += [f"rest {s.rest_days} days"] if s.rest_days is not None else []
        bits += [f"last five: {s.form_points} pts"] if s.form_points is not None else []
        return f"{team}: " + ", ".join(bits)

    pillars = {
        "statistical": [f"goal model: {model_lam:.2f} - {model_mu:.2f} expected goals",
                        f"base used: {base_name}" + (f" -> {market_goals[0]:.2f} - {market_goals[1]:.2f}"
                                                     if market_goals else ""),
                        f"final: {lam:.2f} - {mu:.2f} expected goals"] + [f"measured variable: {x}" for x in measured],
        "physical": [n for n in found.notes if "missing" in n or "European" in n]
                    + [n for n in found.ignored if "missing" in n or "European" in n]
                    + ["injuries, suspensions and fatigue: from the news passed in (none given)" if not news else ""],
        "psychological": [stakes(home, h), stakes(away, a)]
                         + (["city derby: measured -10% goals for both teams"] if derby(home, away) else [])
                         + [n for n in found.ignored if "coach" in n or "form" in n],
        "environmental": [f"home advantage in {LEAGUES[league]}: x{math.exp(ratings.home.get(league, 0.0)):.2f} goals "
                          "(fitted on the last 3 years)"]
                         + [n for n in found.notes + found.ignored if "midweek" in n or "weather" in n],
        "tactical": [_style(archive, home, day), _style(archive, away, day)],
    }
    pillars = {k: [x for x in v if x] for k, v in pillars.items()}
    return Analysis(league, day, home, away, base_name, lam, mu, probabilities, out["scores"], offers, pillars, found,
                    (model_lam, model_mu), market_goals, warnings)


def compose(analyses: list[Analysis], mode: str = "probability", size: int | None = None,
            markets: tuple[str, ...] = PROBABILITY_MARKETS, min_edge: float = 0.05, max_price: float = 10.0) -> dict:
    picks = []
    if mode == "value":
        for a in analyses:
            good = [o for o in a.offers if o["outcome"] in markets and o["edge"] > min_edge and o["price"] <= max_price]
            if good:
                best = max(good, key=lambda o: o["edge"])
                picks.append({"match": a.title, "league": a.league, "day": a.day.isoformat(), "pick": best["outcome"],
                              "probability": best["probability"], "fair_price": best["fair_price"],
                              "price": best["price"], "book": best["book"], "edge": best["edge"]})
        picks.sort(key=lambda p: -p["edge"])
    else:
        for a in analyses:
            key = max(markets, key=lambda k: a.probabilities.get(k, 0.0))
            offered = [o for o in a.offers if o["outcome"] == key]
            best = max(offered, key=lambda o: o["price"]) if offered else None
            picks.append({"match": a.title, "league": a.league, "day": a.day.isoformat(), "pick": key,
                          "probability": a.probabilities[key], "fair_price": market.fair_odds(a.probabilities[key]),
                          "price": best["price"] if best else None, "book": best["book"] if best else None,
                          "edge": best["edge"] if best else None})
        picks.sort(key=lambda p: -p["probability"])
    if size:
        picks = picks[: int(size)]
    chance = math.prod(p["probability"] for p in picks) if picks else 0.0
    priced = [p for p in picks if p.get("price")]
    total_price = math.prod(p["price"] for p in priced) if priced and len(priced) == len(picks) else None
    return {"mode": mode, "picks": picks, "slip_probability": chance, "slip_price": total_price,
            "slip_expected_return": (chance * total_price - 1.0) if total_price else None}


def _pct(p) -> str:
    return "-" if p is None else f"{100 * p:.1f}%"


def _network_line(learned: dict) -> str:
    part = learned.get("neural") or {}
    if not part:
        return "- Residual neural network: not measured yet."
    state = "ON (it beat the method)" if part.get("enabled") else "OFF (it did not beat the method)"
    return (f"- Residual neural network: {state}; judged score {part.get('judge_score', 0):.5f} against "
            f"{part.get('method_score', 0):.5f} of the method (lower is better). It is measured again by football_study.")


def report(analyses: list[Analysis], slip: dict, learned: dict, data_note: str = "") -> str:
    lines = ["# Football slip analysis", ""]
    if data_note:
        lines += [data_note, ""]
    lines += ["## Summary of the crossed data",
              f"- Matches analysed: {len(analyses)}; base of each: the sharpest bookmaker prices without their margin "
              "(Shin), else the goal model (Dixon-Coles, time-weighted, Serie A + B together).",
              f"- Variables applied beyond the prices: only those confirmed on held-out seasons "
              f"({', '.join(learned.get('coefficients') or {}) or 'none'}); rejected after measurement: "
              f"{', '.join(learned.get('rejected') or {})}.",
              _network_line(learned), ""]
    lines += ["## The slip", f"Mode: **{slip['mode']}**"]
    lines += ["", "| # | Match | Pick | Probability | Fair odds | Best price (book) | Edge |", "|---|---|---|---|---|---|---|"]
    for i, p in enumerate(slip["picks"], 1):
        price = f"{p['price']:.2f} ({p['book']})" if p.get("price") else "-"
        edge = "-" if p.get("edge") is None else f"{100 * p['edge']:+.1f}%"
        lines.append(f"| {i} | {p['match']} ({p['league']}, {p['day']}) | {LABELS.get(p['pick'], p['pick'])} | "
                     f"{_pct(p['probability'])} | {p['fair_price']:.2f} | {price} | {edge} |")
    if not slip["picks"]:
        lines.append("| - | no pick passes the rules of this mode | | | | | |")
    lines += ["", f"**Chance that the whole slip wins: {_pct(slip['slip_probability'])}** (the matches are "
              "independent: the chances multiply)."]
    if slip.get("slip_price"):
        lines.append(f"Slip price {slip['slip_price']:.2f}; expected return per unit {100 * slip['slip_expected_return']:+.1f}% "
                     "(negative = the bookmaker's margin wins in the long run).")
    measured = learned.get("slips") or []
    if measured:
        lines.append("Measured on 2024-26 (slips of the N most likely picks of each week): " + "; ".join(
            f"{s['picks']} picks forecast {_pct(s['forecast'])}, won {_pct(s['won'])}" for s in measured) + ".")
    if slip["mode"] == "value":
        lines.append("Value measured on 2024-26 (one unit per price with edge > 5%): " + "; ".join(
            f"{v['book']}: {v['bets']} prices, hit {_pct(v['hit'])}, return {100 * v['roi']:+.1f}% "
            f"(95% interval {100 * v['low']:+.0f}% / {100 * v['high']:+.0f}%)" for v in learned.get("value", [])
            if v["edge_over"] == 0.05) + ". The intervals include zero: an edge is not proven yet.")
    lines += ["", "## Matches", "",
              "| Match | Exp. goals | 1 | X | 2 | 1X | X2 | Over 2.5 | Under 2.5 | Goal | Likeliest scores |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
    for a in analyses:
        p = a.probabilities
        top = ", ".join(f"{s} {100 * q:.0f}%" for s, q in a.top_scores[:3])
        lines.append(f"| {a.title} | {a.lam:.2f}-{a.mu:.2f} | {_pct(p['1'])} | {_pct(p['X'])} | {_pct(p['2'])} | "
                     f"{_pct(p['1X'])} | {_pct(p['X2'])} | {_pct(p['over_2.5'])} | {_pct(p['under_2.5'])} | "
                     f"{_pct(p['goal'])} | {top} |")
    for a in analyses:
        lines += ["", f"### {a.title} ({LEAGUES[a.league]}, {a.day.isoformat()})"]
        for pillar, items in a.pillars.items():
            lines.append(f"- **{pillar}**: " + "; ".join(items))
        lines += [f"- warning: {w}" for w in a.warnings]
    calibration = learned.get("calibration") or []
    if calibration:
        lines += ["", "Calibration measured on 2024-26 (1,520 matches): " + "; ".join(
            f"said {c['forecast']} -> happened {_pct(c['happened'])}" for c in calibration) + "."]
    lines += ["", f"> {DISCLAIMER}"]
    return "\n".join(lines)


__all__ = ["DISCLAIMER", "LABELS", "PROBABILITY_MARKETS", "Analysis", "analyse", "compose", "report", "resolve"]
