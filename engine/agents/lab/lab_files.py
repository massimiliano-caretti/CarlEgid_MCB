"""
The evaluation lab's files of one user (LAB-1), plain JSON beside SG-4's replay folder (formats in docs/LAB.md):

  <data_dir>/lab/<user>/gates.jsonl          one line per release-gate run (its report), appended
  <data_dir>/lab/<user>/ab/<id>.json         one A/B verdict (the newest MAX_VERDICTS kept)
  <data_dir>/lab/<user>/idle.jsonl           one line per unattended idle run (what ran, how it ended)
  <data_dir>/lab/<user>/dismissed.json       the replays whose "pin it" offer the user dismissed
  <data_dir>/lab/<user>/cases/<id>.json      the user's own scripted cases (beside the repository's eval/lab/cases)

<user> is the account id ("guest" without an account), as in data/replay/. A line that cannot be read is skipped.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.agents.replay.records import append_line, read_json, read_lines, user_key, write_json
from engine.core.ids import is_valid_id

FOLDER = "lab"
MAX_VERDICTS = 100
MAX_DISMISSED = 500


class LabFiles:
    """The lab folder of one user (module docstring)."""

    def __init__(self, data_dir: Path | str, user_id: str | None):
        self.user_id = user_id
        self.folder = Path(data_dir) / FOLDER / user_key(user_id)
        self.gates_file = self.folder / "gates.jsonl"
        self.idle_file = self.folder / "idle.jsonl"
        self.dismissed_file = self.folder / "dismissed.json"
        self.ab_dir = self.folder / "ab"
        self.cases_dir = self.folder / "cases"

    # ------------------------------------------------------------------ gate runs
    def gates(self) -> list[dict[str, Any]]:
        return [g for g in read_lines(self.gates_file) if g.get("id")]

    def last_gate(self) -> dict[str, Any] | None:
        found = self.gates()
        return found[-1] if found else None

    def add_gate(self, report: dict[str, Any]) -> None:
        append_line(self.gates_file, report)

    # ------------------------------------------------------------------ A/B verdicts
    def write_verdict(self, verdict: dict[str, Any]) -> Path:
        if not is_valid_id(verdict.get("id", "")):
            raise ValueError(f"invalid verdict id {verdict.get('id')!r}")
        path = self.ab_dir / f"{verdict['id']}.json"
        write_json(path, verdict)
        olds = sorted(self.ab_dir.glob("*.json"), key=lambda p: p.stat().st_mtime)
        for old in olds[:-MAX_VERDICTS]:
            old.unlink(missing_ok=True)
        return path

    def verdicts(self, limit: int = 10) -> list[dict[str, Any]]:
        try:
            paths = sorted(self.ab_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
        except OSError:
            return []
        return [v for v in (read_json(p) for p in paths) if v]

    # ------------------------------------------------------------------ idle runs
    def idle_runs(self) -> list[dict[str, Any]]:
        return read_lines(self.idle_file)

    def add_idle_run(self, line: dict[str, Any]) -> None:
        append_line(self.idle_file, line)

    # ------------------------------------------------------------------ offers dismissed
    def dismissed(self) -> list[str]:
        return [str(i) for i in (read_json(self.dismissed_file) or {}).get("replays") or []]

    def dismiss(self, replay_id: str) -> None:
        kept = [i for i in self.dismissed() if i != replay_id][-(MAX_DISMISSED - 1):]
        write_json(self.dismissed_file, {"format": 1, "replays": [*kept, replay_id]})
