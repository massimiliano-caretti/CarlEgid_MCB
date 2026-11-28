"""
The news of the day the archive cannot know, as bounded factors on the expected goals. The prices already hold most
team news (the closing price holds the line-ups), so a factor is applied to a market base only when the news came out
AFTER the prices (`news_after_prices`), and always to a base from the goal model alone. Sizes from the literature
(the research of 2026-11-08), each with its cap; never stacked beyond it.

  absences      share (0-1) of the team's attacking output missing (top scorer, playmaker...: minutes x goals+assists)
                -> own goals x (1 - 0.5 * share), floor 0.88 (Arntzen & Hvattum 2021: the starting XI matters)
                share of the defence missing (goalkeeper, centre-backs) -> the opponent's goals x (1 + 0.4 * share),
                cap 1.10
  congestion    a European match within 3 days before: own goals x 0.97 (Stuettgen 2025; Bengtsson 2013)
  midweek       a league match on a weekday: half the home advantage (Krumer & Lechner 2018)
  weather       only an extreme one (waterlogged pitch, storm): both teams x 0.95 (evidence weak: Zhong 2024)
  coach_change  no effect on the mean (De Paola & Scoppa 2012 on Serie A; van Ours 2026): noted, never applied
  morale/form   no effect beyond the ratings and the prices (Parsons & Rohde 2015): noted, never applied
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

ATTACK_FLOOR = 0.88
CONCEDE_CAP = 1.10
CONGESTION = 0.97
WEATHER = 0.95


@dataclass
class Factors:
    home: float = 1.0
    away: float = 1.0
    notes: list[str] = field(default_factory=list)          # what was applied and why
    ignored: list[str] = field(default_factory=list)        # what was given and is not applied (and why)


def _share(value) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return 0.0


def factors(news: dict | None, market_base: bool, home_advantage: float) -> Factors:
    """news: {"home": {...}, "away": {...}, "midweek": bool, "weather": "extreme"|..., "news_after_prices": bool}
    with per team: attack_missing, defence_missing (0-1), european_match_days_before (int), coach_change,
    notes (free text, shown)."""
    out = Factors()
    news = news or {}
    applies = not market_base or bool(news.get("news_after_prices"))
    reason = "already in the prices (the news came out before them)"
    for side in ("home", "away"):
        team = news.get(side) or {}
        other = "away" if side == "home" else "home"
        attack = 1.0 - 0.5 * _share(team.get("attack_missing"))
        attack = max(ATTACK_FLOOR, attack)
        concede = min(CONCEDE_CAP, 1.0 + 0.4 * _share(team.get("defence_missing")))
        for value, target, label in ((attack, side, f"{side} attack missing"), (concede, other, f"{side} defence missing")):
            if value == 1.0:
                continue
            if applies:
                setattr(out, target, getattr(out, target) * value)
                out.notes.append(f"{label}: {target} goals x{value:.2f}")
            else:
                out.ignored.append(f"{label} (x{value:.2f}): {reason}")
        days = team.get("european_match_days_before")
        if isinstance(days, (int, float)) and 0 < days <= 3:
            if applies:
                setattr(out, side, getattr(out, side) * CONGESTION)
                out.notes.append(f"{side}: European match {int(days)} days before, goals x{CONGESTION}")
            else:
                out.ignored.append(f"{side} European match {int(days)} days before: {reason}")
        if team.get("coach_change"):
            out.ignored.append(f"{side} new coach: no effect on average (De Paola & Scoppa 2012, Serie A)")
        if team.get("form") or team.get("morale"):
            out.ignored.append(f"{side} form / morale: no effect beyond ratings and prices (Parsons & Rohde 2015)")
    if news.get("midweek") and home_advantage:
        value = math.exp(-0.5 * home_advantage)
        if applies:
            out.home *= value
            out.notes.append(f"midweek league match: half the home advantage, home goals x{value:.2f}")
        else:
            out.ignored.append(f"midweek league match: {reason}")
    if str(news.get("weather") or "").lower() in ("extreme", "storm", "waterlogged", "heavy_rain"):
        out.home *= WEATHER
        out.away *= WEATHER
        out.notes.append(f"extreme weather ({news['weather']}): both teams' goals x{WEATHER} (weak evidence)")
    return out


__all__ = ["Factors", "factors"]
