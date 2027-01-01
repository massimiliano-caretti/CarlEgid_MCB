"""
Voice enrollment: a short sample of a known voice, stored on this computer as an embedding, per user.

data/voiceprints/<user>/<slug>.json = {"name", "prints": {<embedding model id>: {"vector", "seconds", "created_at"}}}.
Only the embedding is kept (not the audio). A print is compared only with speakers embedded by the SAME model (an
ECAPA vector and a ResNet vector are not comparable). Each user sees only their own voices; the owner (or a guest of
a single-user install, user None) uses the "_local" folder. Removing a voice is CarlEgid's own data, done only on the
user's explicit request (the tool asks for confirmation).
"""

from __future__ import annotations

import json
import re
import threading
import unicodedata
from pathlib import Path

import numpy as np

from engine.core.ids import is_valid_id, utc_now_iso

FOLDER = "voiceprints"
LOCAL_USER = "_local"
MAX_NAME_CHARS = 80


class VoiceError(ValueError):
    """The request cannot be carried out (the text is shown to the user)."""


def slug(name: str) -> str:
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", plain.lower()).strip("_")[:60] or "voice"


class VoiceprintStore:
    def __init__(self, root: Path):
        self.root = root
        self._lock = threading.Lock()

    def _folder(self, user_id: str | None) -> Path:
        return self.root / (user_id if user_id and is_valid_id(user_id) else LOCAL_USER)

    def _path(self, user_id: str | None, name: str) -> Path:
        return self._folder(user_id) / f"{slug(name)}.json"

    def _read(self, path: Path) -> dict | None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) and isinstance(data.get("prints"), dict) else None
        except (OSError, ValueError):
            return None

    def enroll(self, user_id: str | None, name: str, model_id: str, vector: np.ndarray, seconds: float,
               replace: bool = False) -> dict:
        name = " ".join(str(name or "").split())[:MAX_NAME_CHARS]
        if not name:
            raise VoiceError("the voice needs a name")
        with self._lock:
            path = self._path(user_id, name)
            data = self._read(path) or {"name": name, "prints": {}}
            if model_id in data["prints"] and not replace:
                raise VoiceError(f"a voice named {data['name']} is already enrolled: ask the user whether to replace "
                                 "it (replace: true)")
            data["name"] = name
            data["prints"][model_id] = {"vector": [round(float(x), 6) for x in np.asarray(vector).ravel()],
                                        "seconds": round(float(seconds), 1), "created_at": utc_now_iso()}
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(path.name + ".tmp")
            temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            temporary.replace(path)
            return data

    def voices(self, user_id: str | None, model_id: str | None = None) -> dict[str, np.ndarray]:
        """{name: vector} of this user (only the prints made by model_id when it is given)."""
        found: dict[str, np.ndarray] = {}
        folder = self._folder(user_id)
        for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
            data = self._read(path)
            if data is None:
                continue
            for model, entry in data["prints"].items():
                if model_id is None or model == model_id:
                    found[str(data.get("name") or path.stem)] = np.asarray(entry.get("vector") or [], dtype=np.float32)
                    break
        return found

    def listing(self, user_id: str | None) -> list[dict]:
        folder = self._folder(user_id)
        rows = []
        for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
            data = self._read(path)
            if data is not None:
                rows.append({"name": data.get("name") or path.stem, "models": sorted(data["prints"]),
                             "seconds": max((p.get("seconds") or 0 for p in data["prints"].values()), default=0)})
        return rows

    def forget(self, user_id: str | None, name: str) -> bool:
        """Removes one enrolled voice of this user (only on the user's explicit request)."""
        with self._lock:
            path = self._path(user_id, name)
            if not path.is_file():
                return False
            path.unlink()
            return True
