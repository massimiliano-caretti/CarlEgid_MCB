"""The calibration states, one per machine fingerprint + model, in data/llamacpp_calibration.json (P3-17)."""

from __future__ import annotations

import json
import time
from pathlib import Path

from engine.llm.backends.llamacpp.common import logger

FILE_NAME = "llamacpp_calibration.json"
MAX_ENTRIES = 32                 # the oldest entries go (a machine change or a removed model leaves one behind)


class CalibrationStore:
    def __init__(self, file: Path):
        self._file = Path(file)
        self._entries: dict[str, dict] = self._load()

    def _load(self) -> dict[str, dict]:
        try:
            data = json.loads(self._file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            logger.warning("llama.cpp calibration file unreadable (%s): the search starts again", exc)
            return {}
        entries = data.get("entries") if isinstance(data, dict) else None
        return {str(k): v for k, v in (entries or {}).items() if isinstance(v, dict)}

    @staticmethod
    def key(fingerprint: str, model: str) -> str:
        return f"{fingerprint}|{model}"

    def get(self, key: str) -> dict | None:
        return self._entries.get(key)

    def put(self, key: str, state: dict) -> None:
        state["updated"] = time.time()
        self._entries[key] = state
        if len(self._entries) > MAX_ENTRIES:
            oldest = sorted(self._entries, key=lambda k: float(self._entries[k].get("updated") or 0))
            for stale in oldest[:len(self._entries) - MAX_ENTRIES]:
                self._entries.pop(stale, None)
        self.save()

    def save(self) -> None:
        from engine.core.atomic_write import atomic_write

        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self._file, json.dumps({"entries": self._entries}, indent=1, sort_keys=True))
        except OSError as exc:
            logger.warning("llama.cpp calibration not saved: %s", exc)

    def entries(self) -> dict[str, dict]:
        return dict(self._entries)
