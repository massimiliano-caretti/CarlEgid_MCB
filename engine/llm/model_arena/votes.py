"""
The Model Arena's own small table: <data>/model_arena/votes.sqlite3, one row per finished run (the two models in their
A / B places, blind or not, the measurements) and its vote (a, b or tie; a new vote on the same run replaces the old,
a misclick can be put right). The prompt and the answers are never kept. The win table counts the voted runs per
model pair, whichever model was A, and per model; the ratings (ratings.py) read every voted run from it.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from engine.llm.model_arena.request import pair_key

CHOICES = ("a", "b", "tie")
_LOCK = threading.Lock()


def votes_path(settings: Any) -> Path:
    return Path(settings.paths.data_dir) / "model_arena" / "votes.sqlite3"


class ArenaVotes:
    def __init__(self, path: Path):
        self.path = Path(path)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """One transaction under the lock, the connection closed afterwards."""
        with _LOCK:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self.path, timeout=2.0)
            try:
                with db:
                    db.execute("CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, at REAL, model_a TEXT, "
                               "model_b TEXT, blind INTEGER, metrics TEXT, vote TEXT, voted_at REAL)")
                    yield db
            finally:
                db.close()

    def save_run(self, run_id: str, model_a: str, model_b: str, blind: bool, metrics: dict) -> None:
        with self._connect() as db:
            db.execute("INSERT OR REPLACE INTO runs VALUES (?, ?, ?, ?, ?, ?, NULL, NULL)",
                       (run_id, time.time(), model_a, model_b, int(bool(blind)), json.dumps(metrics)))

    def vote(self, run_id: str, choice: str) -> dict | None:
        """Records the vote; the run's row (models, blind, measurements, vote), None when no such run finished."""
        if choice not in CHOICES:
            raise ValueError(choice)
        with self._connect() as db:
            row = db.execute("SELECT model_a, model_b, blind, metrics FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None:
                return None
            db.execute("UPDATE runs SET vote = ?, voted_at = ? WHERE id = ?", (choice, time.time(), run_id))
        return {"run_id": run_id, "vote": choice, "models": {"a": row[0], "b": row[1]}, "blind": bool(row[2]),
                "metrics": json.loads(row[3] or "{}")}

    def signature(self) -> tuple[int, float | None]:
        """(voted runs, the last vote's time): it changes with every new or replaced vote (the ratings' cache key)."""
        if not self.path.is_file():
            return (0, None)
        with self._connect() as db:
            count, last = db.execute("SELECT COUNT(*), MAX(voted_at) FROM runs WHERE vote IS NOT NULL").fetchone()
        return (int(count), last)

    def voted_runs(self) -> list[tuple[str, str, str, bool]]:
        """Every voted run as (model_a, model_b, vote, blind), for the ratings (engine/llm/model_arena/ratings.py)."""
        if not self.path.is_file():
            return []
        with self._connect() as db:
            rows = db.execute("SELECT model_a, model_b, vote, blind FROM runs WHERE vote IS NOT NULL").fetchall()
        return [(a, b, vote, bool(blind)) for a, b, vote, blind in rows]

    def wins(self) -> dict:
        """{"pairs": [{first, second, first_wins, second_wins, ties, votes}], "models": [{name, wins, losses, ties,
        votes, win_rate}]}, the most voted pair and the best model first."""
        if not self.path.is_file():
            return {"pairs": [], "models": []}
        with self._connect() as db:
            rows = db.execute("SELECT model_a, model_b, vote, COUNT(*) FROM runs WHERE vote IS NOT NULL "
                              "GROUP BY model_a, model_b, vote").fetchall()
        pairs: dict[tuple[str, str], dict] = {}
        models: dict[str, dict] = {}
        for model_a, model_b, vote, count in rows:
            first, second = pair_key(model_a, model_b)
            pair = pairs.setdefault((first, second), {"first": first, "second": second, "first_wins": 0,
                                                      "second_wins": 0, "ties": 0, "votes": 0})
            pair["votes"] += count
            for name in (model_a, model_b):
                models.setdefault(name, {"name": name, "wins": 0, "losses": 0, "ties": 0, "votes": 0})["votes"] += count
            if vote == "tie":
                pair["ties"] += count
                models[model_a]["ties"] += count
                models[model_b]["ties"] += count
                continue
            winner, loser = (model_a, model_b) if vote == "a" else (model_b, model_a)
            pair["first_wins" if winner == first else "second_wins"] += count
            models[winner]["wins"] += count
            models[loser]["losses"] += count
        for model in models.values():
            model["win_rate"] = round((model["wins"] + model["ties"] / 2) / model["votes"], 3) if model["votes"] else 0
        return {"pairs": sorted(pairs.values(), key=lambda p: (-p["votes"], p["first"], p["second"])),
                "models": sorted(models.values(), key=lambda m: (-m["win_rate"], -m["votes"], m["name"]))}
