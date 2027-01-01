"""
Per-step result cache of a recipe run with sub_recipes: an interrupted run resumes from the finished steps.

A run is identified by what makes it the same work: the parent recipe (normalized), its parameter values, the user,
the project folder and the chosen model. Each step is identified by its position, its name, the sub-recipe's own
text (normalized) and its rendered values, so editing one sub-recipe re-runs only that step. A step is cached only
when it succeeded (checks passed, or no checks); a failed step runs again next time.

The cache is one JSON file per run in data/recipe_runs/ (CarlEgid's own data, never a user file), written atomically
after every step and removed when the whole run ends well; a run that failed or was interrupted keeps it, so running
the same recipe with the same values again reuses the finished steps and gives the reduce step the same inputs.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

CACHE_DIR_NAME = "recipe_runs"
MAX_RESULT_CHARS = 20_000


def _digest(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:32]


def run_key(recipe_yaml: str, values: dict[str, str], user_id: str | None, project_folder: Path | None,
            model: str | None) -> str:
    return _digest("run", recipe_yaml, dict(values), user_id or "", str(project_folder or ""), model or "")


def step_key(index: int, name: str, recipe_yaml: str, values: dict[str, str]) -> str:
    return _digest("step", index, name, recipe_yaml, dict(values))


class StepCache:
    """The finished steps of one run (see the module docstring)."""

    def __init__(self, data_dir: Path, key: str):
        self.path = Path(data_dir) / CACHE_DIR_NAME / f"{key}.json"
        self._steps: dict[str, dict] = {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self._steps = data.get("steps", {}) if isinstance(data, dict) and isinstance(data.get("steps"), dict) else {}
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:             # a damaged cache only costs a re-run of the steps
            logger.warning("Recipe step cache %s not read: %s", self.path.name, exc)

    def get(self, key: str) -> dict | None:
        entry = self._steps.get(key)
        return entry if isinstance(entry, dict) and isinstance(entry.get("result"), str) else None

    def put(self, key: str, entry: dict) -> None:
        self._steps[key] = {**entry, "result": str(entry.get("result") or "")[:MAX_RESULT_CHARS], "saved_at": time.time()}
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(dir=self.path.parent, prefix=".step-", suffix=".tmp")
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump({"steps": self._steps}, stream, ensure_ascii=False)
            os.replace(temporary, self.path)
            temporary = None
        except OSError as exc:                            # not resumable, but the run itself goes on
            logger.warning("Recipe step cache %s not written: %s", self.path.name, exc)
        finally:
            if temporary is not None:                     # our own half-written temporary file
                Path(temporary).unlink(missing_ok=True)

    def clear(self) -> None:
        """The run ended well: its cache (CarlEgid's own file) is no longer needed."""
        self._steps = {}
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("Recipe step cache %s not removed: %s", self.path.name, exc)
