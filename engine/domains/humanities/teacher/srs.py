"""
Spaced repetition with FSRS-4.5 (Free Spaced Repetition Scheduler, open-spaced-repetition, MIT), default parameters.

A card has a stability S (days until the recall probability falls to 90 %) and a difficulty D (1-10). A review grade is
1 again, 2 hard, 3 good, 4 easy. The next interval is the number of days after which the predicted recall probability
equals the desired retention (0.9 by default). Formulas: https://github.com/open-spaced-repetition/fsrs4anki/wiki
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta

# FSRS-4.5 default weights
W = (0.4872, 1.4003, 3.7145, 13.8206, 5.1618, 1.2298, 0.8975, 0.031, 1.6474, 0.1367, 1.0461, 2.1072, 0.0793,
     0.3246, 1.587, 0.2272, 2.8755)
DECAY = -0.5
FACTOR = 19 / 81                       # R(S, S) = 0.9
GRADES = {"again": 1, "hard": 2, "good": 3, "easy": 4}
MAX_INTERVAL_DAYS = 36500


@dataclass
class CardState:
    stability: float = 0.0             # days; 0 = never reviewed
    difficulty: float = 0.0
    due: str = ""                      # ISO date of the next review ("" = new card, due now)
    last_review: str = ""              # ISO date
    reviews: int = 0
    lapses: int = 0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict | None) -> "CardState":
        data = data or {}
        return cls(**{key: data[key] for key in cls.__dataclass_fields__ if key in data})


def grade_value(grade) -> int:
    if isinstance(grade, str) and grade.strip().lower() in GRADES:
        return GRADES[grade.strip().lower()]
    value = int(grade)
    if value not in (1, 2, 3, 4):
        raise ValueError("grade must be 1-4 or again / hard / good / easy")
    return value


def retrievability(elapsed_days: float, stability: float) -> float:
    """Predicted probability of recalling a card `elapsed_days` after its last review."""
    if stability <= 0:
        return 0.0
    return (1 + FACTOR * max(0.0, elapsed_days) / stability) ** DECAY


def interval_days(stability: float, retention: float = 0.9) -> int:
    """Whole days until the recall probability falls to `retention` (at least 1)."""
    if not 0.5 <= retention < 1:
        raise ValueError("desired retention must be between 0.5 and 0.99")
    days = stability / FACTOR * (retention ** (1 / DECAY) - 1)
    return int(min(MAX_INTERVAL_DAYS, max(1, round(days))))


def _clamp_difficulty(value: float) -> float:
    return min(10.0, max(1.0, value))


def _initial_difficulty(grade: int) -> float:
    return W[4] - (grade - 3) * W[5]


def review(state: CardState, grade, today: date | None = None, retention: float = 0.9) -> CardState:
    """The card's new state after a review with `grade` on `today`."""
    grade = grade_value(grade)
    today = today or date.today()
    new = CardState(**state.to_dict())
    if state.reviews == 0 or state.stability <= 0:
        new.stability = W[grade - 1]
        new.difficulty = _clamp_difficulty(_initial_difficulty(grade))
    else:
        last = date.fromisoformat(state.last_review) if state.last_review else today
        r = retrievability((today - last).days, state.stability)
        d, s = state.difficulty, state.stability
        if grade == 1:
            new.stability = min(s, W[11] * d ** -W[12] * ((s + 1) ** W[13] - 1) * math.exp(W[14] * (1 - r)))
            new.lapses += 1
        else:
            hard = W[15] if grade == 2 else 1.0
            easy = W[16] if grade == 4 else 1.0
            new.stability = s * (math.exp(W[8]) * (11 - d) * s ** -W[9] * (math.exp(W[10] * (1 - r)) - 1)
                                 * hard * easy + 1)
        moved = d - W[6] * (grade - 3)
        new.difficulty = _clamp_difficulty(W[7] * _initial_difficulty(4) + (1 - W[7]) * moved)
    new.reviews += 1
    new.last_review = today.isoformat()
    new.due = (today + timedelta(days=interval_days(new.stability, retention))).isoformat()
    new.stability = round(new.stability, 4)
    new.difficulty = round(new.difficulty, 4)
    return new


def is_due(state: CardState, today: date | None = None) -> bool:
    today = today or date.today()
    return not state.due or date.fromisoformat(state.due) <= today


def recall_now(state: CardState, today: date | None = None) -> float:
    """Predicted recall probability today (0 for a new card)."""
    if not state.last_review:
        return 0.0
    today = today or date.today()
    return retrievability((today - date.fromisoformat(state.last_review)).days, state.stability)


def preview(state: CardState, today: date | None = None, retention: float = 0.9) -> dict[str, str]:
    """The due date each grade would give (what Anki shows on its buttons)."""
    today = today or date.today()
    return {name: review(state, value, today, retention).due for name, value in GRADES.items()}


def parse_day(value) -> date:
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    return datetime.fromisoformat(text).date() if text else date.today()
