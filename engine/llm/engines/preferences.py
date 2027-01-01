"""
Each user's engine choice per chat model (the engine selector, engines.selector): "auto" or one engine.

    data/engine_preferences.json    {"version": 1, "users": {"<user>": {"<model>": "<engine>"}}}

"auto" is never stored (no entry = auto), so a user who never chose has nothing in the file and a missing or
unreadable file is everyone on auto: exactly today's behaviour. The local owner with nobody signed in is the user
LOCAL_USER.

Migration (automatic at the first read, idempotent, written back only when something changed):
  - a flat {"<model>": "<engine>"} (the shape of a hand-written first draft) becomes the local owner's choices;
  - {"users": ...} without a version gets version 1;
  - unknown engines, "auto" entries and non-text names are dropped (logged);
  - a file of a NEWER version is read for what this version understands and never rewritten, so going back to an
    older CarlEgid never loses a newer one's choices; unknown top-level keys are kept when the file is rewritten.
The previous version of CarlEgid does not read this file at all: nothing it reads changes.

The file is rewritten atomically and read again only when its mtime changes (a turn's lookup is a stat).
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from engine.core.atomic_write import atomic_write
from engine.llm.engines import AUTO, CHOICES, ENGINES

logger = logging.getLogger(__name__)

FILE_NAME = "engine_preferences.json"
VERSION = 1
LOCAL_USER = "_local"                    # the owner at this computer with nobody signed in
MAX_MODEL_CHARS = 300


def user_key(user_id: str | None) -> str:
    return re.sub(r"[^\w.@-]", "_", str(user_id))[:120] if user_id else LOCAL_USER


def _clean_choices(raw: Any, dropped: list[str]) -> dict[str, str]:
    if not isinstance(raw, dict):
        if raw is not None:
            dropped.append(f"not a mapping: {type(raw).__name__}")
        return {}
    kept: dict[str, str] = {}
    for model, engine in raw.items():
        if not isinstance(model, str) or not model.strip() or len(model) > MAX_MODEL_CHARS:
            dropped.append(f"model {model!r}")
        elif engine == AUTO:
            dropped.append(f"{model}: auto")
        elif engine not in ENGINES:
            dropped.append(f"{model}: {engine!r}")
        else:
            kept[model] = engine
    return kept


def migrate(raw: Any) -> tuple[dict[str, Any], bool]:
    """(the data in the current shape, whether the file must be written back). Idempotent: migrate(migrate(x)[0])
    changes nothing. A newer version is read but never marked for writing."""
    if not isinstance(raw, dict):
        return {"version": VERSION, "users": {}}, raw is not None
    version = raw.get("version")
    dropped: list[str] = []
    source = raw.get("users") if isinstance(raw.get("users"), dict) else {}
    if isinstance(version, int) and version > VERSION:          # a newer CarlEgid wrote it: read, never rewrite
        return {**raw, "users": {str(user): _clean_choices(choices, []) for user, choices in source.items()}}, False
    if "users" in raw:
        users = {str(user): _clean_choices(choices, dropped) for user, choices in source.items()}
        extra = {key: value for key, value in raw.items() if key not in ("version", "users")}
    else:                                                       # the flat shape: the local owner's choices
        users = {LOCAL_USER: _clean_choices({k: v for k, v in raw.items() if k != "version"}, dropped)}
        extra = {}
    users = {user: choices for user, choices in users.items() if choices}
    data = {**extra, "version": VERSION, "users": users}
    if dropped:
        logger.warning("Engine preferences: dropped %s", "; ".join(dropped[:10]))
    return data, data != raw


class EnginePreferences:
    def __init__(self, data_dir: Path | str):
        self.path = Path(data_dir) / FILE_NAME
        self._data: dict[str, Any] = {"version": VERSION, "users": {}}
        self._mtime: int | None = None

    def _read(self) -> dict[str, Any]:
        try:
            mtime = os.stat(self.path).st_mtime_ns
        except OSError:
            self._data, self._mtime = {"version": VERSION, "users": {}}, None
            return self._data
        if mtime == self._mtime:
            return self._data
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:                    # unreadable: everyone on auto, the file left alone
            logger.warning("Engine preferences not read (%s): %s", self.path, exc)
            self._data, self._mtime = {"version": VERSION, "users": {}}, mtime
            return self._data
        data, changed = migrate(raw)
        if changed:
            self._write(data)
            logger.info("Engine preferences migrated to version %s", VERSION)
        else:
            self._data, self._mtime = data, mtime
        return self._data

    def _write(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(self.path, json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True))
        self._data = data
        try:
            self._mtime = os.stat(self.path).st_mtime_ns
        except OSError:
            self._mtime = None

    def get(self, user_id: str | None, model: str) -> str:
        """The user's choice for `model` ("auto" when none)."""
        return ((self._read().get("users") or {}).get(user_key(user_id)) or {}).get(model, AUTO)

    def choices(self, user_id: str | None) -> dict[str, str]:
        return dict((self._read().get("users") or {}).get(user_key(user_id)) or {})

    def set(self, user_id: str | None, model: str, engine: str) -> str:
        """Stores the choice ("auto" removes it) and returns it; ValueError for an unknown engine."""
        if engine not in CHOICES:
            raise ValueError(f"unknown engine {engine!r}: one of {', '.join(CHOICES)}")
        if not model or len(model) > MAX_MODEL_CHARS:
            raise ValueError("model name missing or too long")
        data = self._read()
        if isinstance(data.get("version"), int) and data["version"] > VERSION:
            raise ValueError("data/engine_preferences.json was written by a newer CarlEgid: not changed")
        users = {user: dict(choices) for user, choices in (data.get("users") or {}).items()}
        mine = users.setdefault(user_key(user_id), {})
        if engine == AUTO:
            mine.pop(model, None)
        else:
            mine[model] = engine
        users = {user: choices for user, choices in users.items() if choices}
        if users != data.get("users"):
            self._write({**data, "version": VERSION, "users": users})
        return engine


__all__ = ["EnginePreferences", "FILE_NAME", "LOCAL_USER", "VERSION", "migrate", "user_key"]
