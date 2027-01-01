"""
What the backtest measured, kept as data: the coefficients of the variables that the held-out seasons confirmed, and
how often the agent's forecasts came true. Shipped with the values measured on 2026-11-08 (DEFAULT); a new study
(football_study, after a season or when the user asks) writes <data_dir>/football/learned.json and wins over them.

  DEFAULT  measured on Serie A + B: coefficients fitted on 2016/17-2020/21, variables chosen on 2021/22-2023/24,
           everything judged ONCE on 2024/25-2025/26 (1,520 matches never used to choose anything)
"""

from __future__ import annotations

import json
import os
from pathlib import Path

FILE_NAME = "learned.json"

DEFAULT = {
    "measured_on": "2026-11-08",
    "split": {"fit": "2016/17-2020/21", "choose": "2021/22-2023/24", "judge": "2024/25-2025/26 (1,520 matches)"},
    # a city derby: both teams score 10% less than the prices say (confirmed on the judged seasons)
    "coefficients": {"derby_goals": -0.1},
    "rejected": {
        "model": "the goal model adds nothing to the prices (best weight 0, as in Pitcan 2026 on 19 Serie A seasons)",
        "rest": "days of rest within the league: no effect beyond the prices",
        "form": "last five results: no momentum beyond the prices (Parsons & Rohde 2015)",
        "dead_rubber": "nothing to play for: fitted -3% / +7%, not confirmed on the choice seasons",
        "promoted": "new to the league: +5-7% goals fitted, not confirmed on the choice seasons",
        "threatened": "relegation fight: no effect",
        "weather": "rain / cold / heat / wind of the match day (Open-Meteo archive, 7,716 matches): rain and cold passed "
                   "the choice, the judged seasons got WORSE (0.88724 against 0.88603)",
        "players": "starting XI value vs usual, age, goalkeeper change (Serie A lineups): +0.00007, noise",
        "player_graph": "a learned contribution per player x fatigue x minutes: no gain",
        "referee": "the referee's past home bias: worse",
        "coach_change": "a new coach: no effect (as in De Paola & Scoppa 2012)",
    },
    # most likely market per match vs what happened, on the judged seasons
    "calibration": [
        {"forecast": "70-75%", "mean": 0.744, "happened": 0.790, "picks": 81},
        {"forecast": "75-80%", "mean": 0.779, "happened": 0.794, "picks": 645},
        {"forecast": "80-85%", "mean": 0.820, "happened": 0.819, "picks": 558},
        {"forecast": "85-90%", "mean": 0.871, "happened": 0.868, "picks": 151},
        {"forecast": "90-100%", "mean": 0.922, "happened": 0.953, "picks": 85},
    ],
    # the slip of the N most likely picks of each week, on the judged seasons (73 weeks)
    "slips": [
        {"picks": 1, "forecast": 0.912, "won": 0.904},
        {"picks": 3, "forecast": 0.697, "won": 0.781},
        {"picks": 5, "forecast": 0.495, "won": 0.507},
        {"picks": 8, "forecast": 0.275, "won": 0.306},
    ],
    # value: one unit on every price whose edge passed the threshold, on the judged seasons (95% bootstrap interval)
    "value": [
        {"book": "best price", "edge_over": 0.05, "bets": 105, "hit": 0.37, "roi": 0.121, "low": -0.188, "high": 0.483},
        {"book": "bet365", "edge_over": 0.05, "bets": 33, "hit": 0.52, "roi": 0.461, "low": -0.105, "high": 1.062},
        {"book": "market average", "edge_over": 0.05, "bets": 14, "hit": 0.71, "roi": 0.258, "low": -0.23, "high": 0.65},
        {"book": "best price", "edge_over": 0.02, "bets": 348, "hit": 0.34, "roi": 0.035, "low": -0.13, "high": 0.217},
    ],
    # the residual network (neural.py): trained, sized and stopped like the study, judged on 2024-26: worse, OFF
    "neural": {"enabled": False, "judge_score": 0.88653, "method_score": 0.88603, "hidden": 16, "penalty": 0.01,
               "network": None},
    "market_rps": {"Serie A (bookmakers' average, 2023-26)": 0.1946, "goal model alone": 0.1937},
}


def path(data_folder: Path) -> Path:
    return Path(data_folder) / FILE_NAME


def load(data_folder: Path) -> dict:
    try:
        saved = json.loads(path(data_folder).read_text(encoding="utf-8"))
        if isinstance(saved, dict) and isinstance(saved.get("coefficients"), dict):
            return {**DEFAULT, **saved}
    except (OSError, ValueError):
        pass
    return DEFAULT


def save(data_folder: Path, learned: dict) -> Path:
    target = path(data_folder)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(learned, indent=1, default=str), encoding="utf-8")
    os.replace(temporary, target)
    return target


__all__ = ["DEFAULT", "FILE_NAME", "load", "path", "save"]
