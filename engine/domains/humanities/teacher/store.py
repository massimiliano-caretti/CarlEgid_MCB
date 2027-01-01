"""
What the teacher agent keeps on this computer, per CarlEgid user: <data_dir>/teaching/<user>/

  learners.json        learner profiles (level, goals, interests for analogies, attention minutes, misconceptions,
                       mastered concepts) and their study log
  decks/<deck>.json    flashcard decks with the FSRS state of every card (srs.py)
  quizzes/<id>.json    quizzes WITH their answer key (the key is shown only after the learner answered)
  courses/<id>.json    courses: modules, lessons, materials, calendar, progress (courses.py)
  palaces.json         memory palaces (loci and what is placed on them)

Plain JSON written atomically; nothing leaves this computer. forget() moves a learner's data to CarlEgid's trash
folder <data_dir>/teaching/<user>/.trash instead of deleting it (the never-delete rule).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
from datetime import datetime
from pathlib import Path

_lock = threading.Lock()
SAFE = re.compile(r"[^\w.-]+")


def slug(text: str, fallback: str = "item") -> str:
    value = SAFE.sub("_", str(text or "").strip().lower()).strip("._")[:60]
    return value or fallback


class TeachingStore:
    def __init__(self, data_dir: str | Path, user_id: str | None = None):
        self.root = Path(data_dir).expanduser() / "teaching" / slug(user_id or "owner", "owner")

    # ----------------------------------------------------------------- files
    def _path(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)

    def read(self, *parts: str, default=None):
        path = self._path(*parts)
        if not path.is_file():
            return default
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default

    def write(self, data, *parts: str) -> Path:
        path = self._path(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        with _lock:
            handle, temp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
            try:
                with os.fdopen(handle, "w", encoding="utf-8") as stream:
                    json.dump(data, stream, ensure_ascii=False, indent=1)
                os.replace(temp, path)
            finally:
                if os.path.exists(temp):
                    os.unlink(temp)
        return path

    def names(self, folder: str) -> list[str]:
        directory = self._path(folder)
        return sorted(p.stem for p in directory.glob("*.json")) if directory.is_dir() else []

    def to_trash(self, *parts: str) -> Path | None:
        path = self._path(*parts)
        if not path.exists():
            return None
        trash = self._path(".trash", datetime.now().strftime("%Y%m%d-%H%M%S"))
        trash.mkdir(parents=True, exist_ok=True)
        target = trash / path.name
        shutil.move(str(path), str(target))
        return target

    # -------------------------------------------------------------- learners
    def learners(self) -> dict:
        return self.read("learners.json", default={}) or {}

    def learner(self, name: str = "me") -> dict:
        key = slug(name, "me")
        return self.learners().get(key) or {"name": name or "me", "level": "", "goals": [], "interests": [],
                                            "attention_minutes": 0, "preferences": [], "misconceptions": [],
                                            "mastered": [], "log": [], "created": datetime.now().isoformat()[:19]}

    def save_learner(self, profile: dict) -> dict:
        data = self.learners()
        key = slug(profile.get("name") or "me", "me")
        profile["updated"] = datetime.now().isoformat()[:19]
        data[key] = profile
        self.write(data, "learners.json")
        return profile

    def forget_learner(self, name: str) -> bool:
        data = self.learners()
        key = slug(name, "me")
        if key not in data:
            return False
        trash = self._path(".trash", datetime.now().strftime("%Y%m%d-%H%M%S"))
        trash.mkdir(parents=True, exist_ok=True)
        (trash / f"learner_{key}.json").write_text(json.dumps(data.pop(key), ensure_ascii=False, indent=1),
                                                   encoding="utf-8")
        self.write(data, "learners.json")
        return True
