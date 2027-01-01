"""
Saved analyses, per user: <data>/argus/<user>/<id>.json (one file each, written atomically). The user is the
signed-in user's id (a safe folder name), "local" when there is none (the owner at this computer, the standalone MCP
server). Nothing is ever deleted here; an analysis is listed newest first and read by id.
"""

from __future__ import annotations

import json
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path

LOCAL = "local"
SAFE = re.compile(r"[^A-Za-z0-9_.-]+")
ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")


def folder(data_dir: Path | str, user: str | None) -> Path:
    name = SAFE.sub("_", str(user or LOCAL)).strip("._") or LOCAL
    return Path(data_dir) / "argus" / name[:80]


class AnalysisStore:
    def __init__(self, data_dir: Path | str, user: str | None = None):
        self.root = folder(data_dir, user)

    def save(self, report: dict, kind: str = "text") -> str:
        stamp = datetime.now(timezone.utc)
        analysis_id = f"{stamp:%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"
        record = {"id": analysis_id, "kind": kind, "saved_at": stamp.isoformat(timespec="seconds"), "report": report}
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / f"{analysis_id}.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.replace(path)
        return analysis_id

    def get(self, analysis_id: str) -> dict | None:
        if not ID.match(str(analysis_id or "")):
            return None
        try:
            return json.loads((self.root / f"{analysis_id}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def list(self, limit: int = 50) -> list[dict]:
        """Newest first: id, kind, saved_at, title, score, words."""
        if not self.root.is_dir():
            return []
        rows = []
        for path in sorted(self.root.glob("*.json"), reverse=True)[:max(1, limit)]:
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            report = record.get("report") or {}
            rows.append({"id": record.get("id"), "kind": record.get("kind"), "saved_at": record.get("saved_at"),
                         "title": report.get("title") or (report.get("summary") or "")[:60],
                         "score": report.get("overall_manipulation_score",
                                             (report.get("comparison") or {}).get("sources") and "-"),
                         "words": (report.get("method") or {}).get("words")})
        return rows
